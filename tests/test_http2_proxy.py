from __future__ import annotations

import asyncio
import socket
import ssl

import pytest
from h2.config import H2Configuration
from h2.connection import H2Connection
from h2.events import DataReceived, RequestReceived
from h2.settings import SettingCodes

from xianyu_pipeline import ghelper_proxy as gp, http2_proxy as hp
from test_ghelper_proxy import certificates, finish, profile, socks_login


class EchoProxy:
    """A real HTTP/2 peer that applies stream and connection flow control."""

    def __init__(self, *, status="200", terminate="open", tls=False):
        self.status, self.terminate, self.tls = status, terminate, tls
        self.requests, self.errors, self.active = [], [], set()
        self.received = 0
        self.closed = asyncio.Event()

    async def handle(self, reader, writer):
        self.active.add(asyncio.current_task())
        connection = H2Connection(config=H2Configuration(client_side=False,
            header_encoding="ascii", validate_inbound_headers=False))
        pending = bytearray()
        try:
            if self.tls:
                assert writer.get_extra_info("ssl_object").selected_alpn_protocol() == "h2"
            connection.initiate_connection()
            connection.update_settings({SettingCodes.INITIAL_WINDOW_SIZE: 1024})
            writer.write(connection.data_to_send())
            await writer.drain()
            while data := await reader.read(65536):
                for event in connection.receive_data(data):
                    if isinstance(event, RequestReceived):
                        self.requests.append(event.headers)
                        connection.send_headers(1, [(":status", self.status),
                            ("x-private", "private-account-secret")])
                        if self.terminate == "reset":
                            connection.reset_stream(1)
                    elif isinstance(event, DataReceived):
                        self.received += len(event.data)
                        connection.acknowledge_received_data(event.flow_controlled_length, 1)
                        pending.extend(event.data)
                while pending:
                    count = min(len(pending), connection.local_flow_control_window(1),
                                connection.max_outbound_frame_size)
                    if not count:
                        break
                    connection.send_data(1, bytes(pending[:count]))
                    del pending[:count]
                writer.write(connection.data_to_send())
                await writer.drain()
        except (ConnectionError, ssl.SSLError):
            pass
        except Exception as exc:
            self.errors.append(exc)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except (ConnectionError, ssl.SSLError):
                pass
            self.active.discard(asyncio.current_task())
            self.closed.set()


def test_http2_connect_binary_relay_exceeds_both_flow_windows():
    async def check():
        proxy = EchoProxy()
        server = await asyncio.start_server(proxy.handle, "127.0.0.1", 0)
        raw_reader, raw_writer = await asyncio.open_connection("127.0.0.1", server.sockets[0].getsockname()[1])
        tunnel = None
        try:
            reader, tunnel = await hp.open_tunnel(raw_reader, raw_writer, "149.154.167.51:443")
            # readexactly must release receive credit before its full request is available.
            payload = bytes(range(256)) * 2048
            async def send():
                tunnel.write(payload)
                await tunnel.drain()
            sending = asyncio.create_task(send())
            assert await reader.readexactly(len(payload)) == payload
            await sending
            assert proxy.received == len(payload)
            assert proxy.requests == [[(":method", "CONNECT"), (":authority", "149.154.167.51:443")]]
        finally:
            if tunnel:
                tunnel.close()
                await tunnel.wait_closed()
            server.close()
            await server.wait_closed()
            await proxy.closed.wait()
        assert not proxy.active and not proxy.errors
        assert tunnel.receiver.done()
    asyncio.run(asyncio.wait_for(check(), 10))


def test_http2_receive_buffer_obeys_consumer_backpressure():
    async def check():
        sent = asyncio.Event()
        connections = []
        async def push(reader, writer):
            connection = H2Connection(config=H2Configuration(client_side=False,
                validate_inbound_headers=False))
            connection.initiate_connection()
            writer.write(connection.data_to_send())
            try:
                while data := await reader.read(65536):
                    for event in connection.receive_data(data):
                        if isinstance(event, RequestReceived):
                            connection.send_headers(1, [(":status", "200")])
                            pending = 65535
                            while pending:
                                count = min(pending, connection.max_outbound_frame_size)
                                connection.send_data(1, b"x" * count)
                                pending -= count
                            connections.append(connection)
                            sent.set()
                    writer.write(connection.data_to_send())
                    await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()
        server = await asyncio.start_server(push, "127.0.0.1", 0)
        raw = await asyncio.open_connection("127.0.0.1", server.sockets[0].getsockname()[1])
        reader, tunnel = await hp.open_tunnel(*raw, "149.154.167.51:443")
        try:
            await sent.wait()
            await asyncio.sleep(.02)
            assert connections[0].local_flow_control_window(1) == 0
            assert await reader.readexactly(65535) == b"x" * 65535
        finally:
            tunnel.close()
            await tunnel.wait_closed()
            server.close()
            await server.wait_closed()
    asyncio.run(asyncio.wait_for(check(), 5))


@pytest.mark.parametrize("status", ["400", "407", "503"])
def test_http2_rejection_closes_connection_and_redacts_upstream_headers(status):
    async def check():
        proxy = EchoProxy(status=status)
        server = await asyncio.start_server(proxy.handle, "127.0.0.1", 0)
        raw = await asyncio.open_connection("127.0.0.1", server.sockets[0].getsockname()[1])
        try:
            with pytest.raises(hp.Http2ProxyError, match=f"HTTP {status}") as error:
                await hp.open_tunnel(*raw, "149.154.167.51:443")
            assert "private" not in str(error.value)
            await proxy.closed.wait()
            assert not proxy.active
        finally:
            server.close()
            await server.wait_closed()
    asyncio.run(asyncio.wait_for(check(), 5))


def test_http2_reset_wakes_reader_and_writer_without_private_error():
    async def check():
        proxy = EchoProxy(terminate="reset")
        server = await asyncio.start_server(proxy.handle, "127.0.0.1", 0)
        raw = await asyncio.open_connection("127.0.0.1", server.sockets[0].getsockname()[1])
        reader, tunnel = await hp.open_tunnel(*raw, "149.154.167.51:443")
        try:
            with pytest.raises(ConnectionError, match="HTTP/2"):
                await reader.read(1)
            with pytest.raises(ConnectionError):
                tunnel.write(b"data")
        finally:
            tunnel.close()
            await tunnel.wait_closed()
            server.close()
            await server.wait_closed()
            await proxy.closed.wait()
        assert not proxy.active
    asyncio.run(asyncio.wait_for(check(), 5))


def test_http2_connect_timeout_cancels_receiver_and_closes_socket():
    async def check():
        closed = asyncio.Event()
        async def stall(reader, writer):
            try:
                await reader.read()
            finally:
                writer.close()
                await writer.wait_closed()
                closed.set()
        server = await asyncio.start_server(stall, "127.0.0.1", 0)
        raw = await asyncio.open_connection("127.0.0.1", server.sockets[0].getsockname()[1])
        try:
            with pytest.raises(TimeoutError):
                async with asyncio.timeout(.05):
                    await hp.open_tunnel(*raw, "149.154.167.51:443")
            await closed.wait()
            assert not [task for task in asyncio.all_tasks()
                        if task.get_name() == "GhelperHttp2Tunnel" and not task.done()]
        finally:
            server.close()
            await server.wait_closed()
    asyncio.run(asyncio.wait_for(check(), 5))


def test_ghelper_negotiates_http2_and_relays_concurrent_socks_streams(tmp_path, monkeypatch, certificates):
    async def check():
        cert, key = certificates
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        context.set_alpn_protocols(["h2", "http/1.1"])
        proxy = EchoProxy(tls=True)
        server = await asyncio.start_server(proxy.handle, "127.0.0.1", 0, ssl=context)
        factory, opening = ssl.create_default_context, asyncio.open_connection
        monkeypatch.setattr(gp.ssl, "create_default_context", lambda: factory(cafile=str(cert)))
        async def dns(host, port, **kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("8.8.8.8", port))]
        async def connect(host, port, **kwargs):
            if host == "8.8.8.8":
                assert kwargs["server_hostname"] == "node.example"
                assert kwargs["ssl"].verify_mode == ssl.CERT_REQUIRED
                assert kwargs["ssl"].check_hostname
                port, host = server.sockets[0].getsockname()[1], "127.0.0.1"
            return await opening(host, port, **kwargs)
        monkeypatch.setattr(gp.asyncio, "open_connection", connect)
        folder = profile(tmp_path / "profile", 'var proxy="HTTPS node.example:443";')
        bridge = gp.GhelperBridge(folder)
        # Only override the DNS used to contact the upstream, preserving the real SOCKS listener.
        bridge.loop.getaddrinfo = dns
        payload = bytes(range(256)) * 512
        async def transfer():
            reader, writer, status = await socks_login(bridge)
            try:
                assert status == b"\x01\x00"
                writer.write(b"\x05\x01\x00\x01" + socket.inet_aton("149.154.167.51") + b"\x01\xbb")
                await writer.drain()
                assert (await reader.readexactly(10))[1] == 0
                writer.write(payload)
                await writer.drain()
                assert await reader.readexactly(len(payload)) == payload
            finally:
                await finish(writer)
        try:
            await asyncio.gather(*(transfer() for _ in range(3)))
        finally:
            # Bridge shutdown joins its thread; let its async peer finish afterwards.
            await asyncio.to_thread(bridge.close)
            server.close()
            await server.wait_closed()
            while proxy.active:
                await asyncio.sleep(.01)
        assert len(proxy.requests) == 3 and not proxy.errors
        assert not bridge.thread.is_alive()
    asyncio.run(asyncio.wait_for(check(), 15))
