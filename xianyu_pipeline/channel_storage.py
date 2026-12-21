"""Shared file transactions for channel directories and message catalogs."""
from __future__ import annotations

from contextlib import contextmanager
import json
import logging
import os
from pathlib import Path
import time
from uuid import uuid4


@contextmanager
def channel_write_lock(path: Path):
    """Acquire before reading the snapshot that will be edited and replaced."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt

            # The byte range may extend beyond EOF. Never append a byte per write.
            deadline = time.monotonic() + 15
            while True:
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.05)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def write_channel_json(path: Path, value: dict) -> None:
    """Atomically publish a snapshot while the caller holds the channel lock."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        # Short Windows sharing conflicts can occur while another process reads.
        delays = iter((0.05, 0.1, 0.2, 0.4, 0.8, 1.2, 2.0))
        while True:
            try:
                temporary.replace(path)
                return
            except PermissionError as error:
                delay = next(delays, None)
                if delay is None or (getattr(error, "winerror", None) not in {5, 32}
                                     and error.errno not in {13, 16}):
                    raise
                time.sleep(delay)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            logging.warning("频道缓存临时文件清理失败: %s", temporary)
