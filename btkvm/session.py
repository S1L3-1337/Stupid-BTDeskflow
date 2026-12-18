"""Shared session setup helpers used by the CLI and the GUI."""
from __future__ import annotations

import socket
import time

from . import proto
from .transport import Transport

HANDSHAKE_TIMEOUT = 60.0


def make_info(screen: tuple[int, int], edge: str | None) -> dict:
    return {
        "magic": proto.MAGIC,
        "w": screen[0],
        "h": screen[1],
        "edge": edge or "",
        "name": socket.gethostname(),
    }


def _recv_frame(t: Transport, timeout: float, cancel=None):
    """Wait for one frame while remaining responsive to a cancel event."""
    deadline = time.monotonic() + timeout
    while True:
        if cancel is not None and cancel.is_set():
            raise ConnectionAbortedError("handshake cancelled")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        frame = t.recv_frame(timeout=min(0.25, remaining))
        if frame is not None:
            return frame


def handshake(t: Transport, info: dict, is_server: bool, cancel=None,
              timeout: float | None = None) -> dict:
    wait = HANDSHAKE_TIMEOUT if timeout is None else timeout
    if is_server:
        f = _recv_frame(t, wait, cancel)
        if f is None or f[0] != proto.HELLO:
            raise proto.ProtocolError("peer did not send HELLO")
        peer = proto.unpack_info(f[1])
        if cancel is not None and cancel.is_set():
            raise ConnectionAbortedError("handshake cancelled")
        t.send_frame(proto.welcome(info))
    else:
        if cancel is not None and cancel.is_set():
            raise ConnectionAbortedError("handshake cancelled")
        t.send_frame(proto.hello(info))
        f = _recv_frame(t, wait, cancel)
        if f is None or f[0] != proto.WELCOME:
            raise proto.ProtocolError("peer did not send WELCOME")
        peer = proto.unpack_info(f[1])
    return peer
