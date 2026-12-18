"""Byte-pipe transports: Bluetooth RFCOMM (default) and TCP (for tests)."""
from __future__ import annotations

import errno
import os
import select
import socket
import time
from collections import deque

from . import proto


class TransportClosed(Exception):
    pass


class Transport:
    """Framed, blocking-read stream over a socket."""

    def __init__(self, sock: socket.socket) -> None:
        self.sock = sock
        self._parser = proto.FrameParser()
        self._queue: deque[tuple[int, bytes]] = deque()
        self._closed = False

    def send_frame(self, frame: bytes) -> None:
        if self._closed:
            raise TransportClosed()
        self.sock.sendall(frame)

    def recv_frame(self, timeout: float | None = None) -> tuple[int, bytes] | None:
        """Return the next frame, or None on timeout. Raises TransportClosed."""
        if self._queue:
            return self._queue.popleft()
        if self._closed:
            raise TransportClosed()
        try:
            ready, _, _ = select.select([self.sock], [], [], timeout)
        except (OSError, ValueError) as ex:
            raise TransportClosed(str(ex)) from None
        if not ready:
            return None
        try:
            data = self.sock.recv(4096)
        except OSError as ex:
            raise TransportClosed(str(ex)) from None
        if not data:
            self._closed = True
            raise TransportClosed()
        self._queue.extend(self._parser.feed(data))
        return self._queue.popleft() if self._queue else None

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


# --------------------------------------------------------------------------- #
# RFCOMM
# --------------------------------------------------------------------------- #
def listen_rfcomm(channel: int = 12) -> socket.socket:
    """Bind an RFCOMM channel and listen for one peer.

    Binding a channel needs CAP_NET_ADMIN on many kernels: run as root or grant
    the capability (see README).
    """
    sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM,
                         socket.BTPROTO_RFCOMM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("00:00:00:00:00:00", channel))
    except PermissionError as ex:
        sock.close()
        raise PermissionError(
            "binding RFCOMM channel needs root or CAP_NET_ADMIN "
            "(try: sudo python3 -m btkvm serve ...)"
        ) from ex
    except OSError as ex:
        sock.close()
        if ex.errno in (errno.EADDRINUSE, errno.EBUSY):
            raise OSError(
                errno.EADDRINUSE,
                f"RFCOMM channel {channel} is already in use; "
                "choose another --channel",
            ) from ex
        raise
    sock.listen(1)
    return sock


def connect_rfcomm(mac: str, channel: int = 12, timeout: float = 20.0,
                   cancel=None) -> socket.socket:
    """Connect to an RFCOMM channel.

    Uses a non-blocking connect so `cancel` (a threading.Event) can abort a
    pending attempt promptly, e.g. when the user presses Stop in the GUI.
    """
    if not isinstance(mac, str) or len(mac.split(":")) != 6:
        raise OSError(errno.EINVAL, f"invalid Bluetooth address {mac!r}")
    sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM,
                         socket.BTPROTO_RFCOMM)
    try:
        sock.setblocking(False)
        err = sock.connect_ex((mac, channel))
        pending = {errno.EINPROGRESS, errno.EAGAIN, errno.EWOULDBLOCK,
                   errno.EALREADY}
        if err not in pending and err != 0:
            raise OSError(err, os.strerror(err))
        deadline = time.monotonic() + timeout
        while err != 0:
            if cancel is not None and cancel.is_set():
                raise ConnectionAbortedError("connection cancelled")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(
                    f"timed out connecting to {mac} on channel {channel}")
            _, writable, exceptional = select.select(
                [], [sock], [sock], min(0.25, remaining))
            if not writable and not exceptional:
                continue
            err = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
            if err in pending:
                err = errno.EINPROGRESS
                continue
            if err != 0:
                raise OSError(err, os.strerror(err))
        sock.setblocking(True)
        sock.settimeout(None)
        return sock
    except BaseException:
        try:
            sock.close()
        except OSError:
            pass
        raise


# --------------------------------------------------------------------------- #
# TCP (loopback testing, no Bluetooth needed)
# --------------------------------------------------------------------------- #
def listen_tcp(host: str, port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((host, port))
    sock.listen(1)
    return sock


def connect_tcp(host: str, port: int, timeout: float = 20.0) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    sock.connect((host, port))
    sock.settimeout(None)
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass
    return sock
