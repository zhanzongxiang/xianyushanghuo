"""One HTTP/2 CONNECT stream per TLS connection, with bounded flow control."""
from __future__ import annotations

import asyncio

from h2.config import H2Configuration
from h2.connection import H2Connection
from h2.events import (ConnectionTerminated, DataReceived, ResponseReceived,
                       StreamEnded, StreamReset)
from h2.exceptions import H2Error
from h2.settings import SettingCodes


class Http2ProxyError(RuntimeError):
    """Only fixed messages and numeric HTTP status codes may leave this module."""


class _TunnelReader:
    def __init__(self, tunnel):
        self.tunnel = tunnel

    async def read(self, count=-1):
        if count < 0:
            chunks = []
            while chunk := await self.read(65536):
                chunks.append(chunk)
            return b"".join(chunks)
        data = await self.tunnel.incoming.read(count)
        # Return receive-window credit only as the downstream consumes bytes.
        # Thus a slow Telegram consumer cannot grow the receive buffer unboundedly.
        if data and not self.tunnel.closed:
            self.tunnel.connection.acknowledge_received_data(len(data), 1)
            await self.tunnel.flush()
        return data

    async def readexactly(self, count):
        if count < 0:
            raise ValueError("readexactly size can not be less than zero")
        chunks, remaining = [], count
        while remaining:
            chunk = await self.read(remaining)
            if not chunk:
                raise asyncio.IncompleteReadError(b"".join(chunks), count)
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)


class _TunnelWriter:
    def __init__(self, reader, writer):
        self.upstream_reader, self.upstream_writer = reader, writer
        # RFC 7540 CONNECT has :method and :authority, without :scheme or :path.
        self.connection = H2Connection(config=H2Configuration(
            client_side=True, header_encoding="ascii", validate_outbound_headers=False))
        self.incoming = asyncio.StreamReader()
        self.ready = asyncio.get_running_loop().create_future()
        self.window_changed = asyncio.Event()
        self.pending = bytearray()
        self.closed = False
        self.receiver = None

    async def start(self, authority):
        self.connection.initiate_connection()
        self.connection.update_settings({SettingCodes.ENABLE_PUSH: 0,
                                         SettingCodes.MAX_HEADER_LIST_SIZE: 16384})
        self.connection.send_headers(1, [(":method", "CONNECT"), (":authority", authority)])
        await self.flush()
        self.receiver = asyncio.create_task(self.receive(), name="GhelperHttp2Tunnel")
        await self.ready
        return _TunnelReader(self), self

    async def flush(self):
        if data := self.connection.data_to_send():
            self.upstream_writer.write(data)
            await self.upstream_writer.drain()

    async def receive(self):
        try:
            while data := await self.upstream_reader.read(65536):
                ended = False
                for event in self.connection.receive_data(data):
                    if isinstance(event, ResponseReceived) and event.stream_id == 1:
                        status = dict(event.headers).get(":status", "")
                        if len(status) != 3 or not status.isascii() or not status.isdigit():
                            raise Http2ProxyError("Ghelper HTTPS 节点未返回有效 HTTP/2 CONNECT 响应")
                        if status != "200":
                            raise Http2ProxyError(f"Ghelper HTTPS 节点拒绝转接（HTTP {int(status)}）")
                        if not self.ready.done():
                            self.ready.set_result(None)
                    elif isinstance(event, DataReceived):
                        if event.stream_id != 1 or not self.ready.done():
                            raise Http2ProxyError("Ghelper HTTPS 节点 HTTP/2 协议响应无效")
                        self.incoming.feed_data(event.data)
                        padding = event.flow_controlled_length - len(event.data)
                        if padding:
                            self.connection.acknowledge_received_data(padding, 1)
                    elif isinstance(event, StreamEnded) and event.stream_id == 1:
                        ended = True
                    elif isinstance(event, (StreamReset, ConnectionTerminated)):
                        raise Http2ProxyError("Ghelper HTTPS 节点关闭了 HTTP/2 转接")
                self.window_changed.set()
                await self.flush()
                if ended:
                    break
            if not self.ready.done():
                raise Http2ProxyError("Ghelper HTTPS 节点提前关闭 HTTP/2 CONNECT 连接")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Protocol, TLS, and upstream exception strings can contain private data.
            error = (exc if isinstance(exc, Http2ProxyError) else
                     Http2ProxyError("Ghelper HTTPS 节点 HTTP/2 协议响应无效"))
            if not self.ready.done():
                self.ready.set_exception(error)
            else:
                self.incoming.set_exception(ConnectionError(str(error)))
        finally:
            self.closed = True
            self.window_changed.set()
            self.incoming.feed_eof()
            self.upstream_writer.close()

    def write(self, data):
        if self.closed:
            raise ConnectionError("Ghelper HTTP/2 转接已关闭")
        self.pending.extend(data)

    async def drain(self):
        while self.pending:
            if self.closed:
                raise ConnectionError("Ghelper HTTP/2 转接已关闭")
            self.window_changed.clear()
            try:
                count = min(len(self.pending), self.connection.max_outbound_frame_size,
                            self.connection.local_flow_control_window(1))
                if count:
                    self.connection.send_data(1, bytes(self.pending[:count]))
                    del self.pending[:count]
            except H2Error:
                raise ConnectionError("Ghelper HTTP/2 转接已关闭") from None
            if count:
                await self.flush()
            else:
                await self.window_changed.wait()
        await self.upstream_writer.drain()

    def close(self):
        self.closed = True
        self.pending.clear()
        self.window_changed.set()
        self.incoming.feed_eof()
        if self.receiver and not self.receiver.done():
            self.receiver.cancel()
        self.upstream_writer.close()

    async def wait_closed(self):
        if self.receiver:
            await asyncio.gather(self.receiver, return_exceptions=True)
        await self.upstream_writer.wait_closed()


async def open_tunnel(reader, writer, authority):
    tunnel = _TunnelWriter(reader, writer)
    try:
        return await tunnel.start(authority)
    except BaseException:
        tunnel.close()
        try:
            await asyncio.wait_for(tunnel.wait_closed(), 1)
        except (OSError, TimeoutError):
            pass
        raise
