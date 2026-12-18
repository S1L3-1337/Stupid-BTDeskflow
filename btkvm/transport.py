"""Byte-pipe transports: Bluetooth RFCOMM (default) and TCP (for tests)."""
from __future__ import annotations

import errno
import os
import queue
import select
import socket
import threading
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


_PENDING_CONNECT = {errno.EINPROGRESS, errno.EAGAIN,
                    errno.EWOULDBLOCK, errno.EALREADY}


def _wait_connected(sock: socket.socket, timeout: float, cancel=None,
                    err: int = 0) -> None:
    """Wait for a non-blocking connect to finish, respecting cancel."""
    if err == 0:
        return
    if err not in _PENDING_CONNECT:
        raise OSError(err, os.strerror(err))
    deadline = time.monotonic() + timeout
    while True:
        if cancel is not None and cancel.is_set():
            raise ConnectionAbortedError("connection cancelled")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("timed out connecting")
        _, writable, exceptional = select.select(
            [], [sock], [sock], min(0.25, remaining))
        if not writable and not exceptional:
            continue
        err = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
        if err == 0:
            return
        if err in _PENDING_CONNECT:
            continue
        raise OSError(err, os.strerror(err))


def connect_tcp(host: str, port: int, timeout: float = 20.0,
                cancel=None) -> socket.socket:
    """Connect to a TCP peer, allowing a GUI Stop to abort a pending connect."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as ex:
        raise OSError(errno.EHOSTUNREACH, str(ex)) from None
    last_error: OSError | None = None
    deadline = time.monotonic() + timeout
    for family, kind, proto_num, _canon, address in infos:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("timed out connecting")
        sock = socket.socket(family, kind, proto_num)
        try:
            sock.setblocking(False)
            err = sock.connect_ex(address)
            _wait_connected(sock, remaining, cancel, err)
            sock.setblocking(True)
            sock.settimeout(None)
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
            return sock
        except (ConnectionAbortedError, TimeoutError):
            try:
                sock.close()
            except OSError:
                pass
            raise
        except OSError as ex:
            last_error = ex
            try:
                sock.close()
            except OSError:
                pass
    if last_error is not None:
        raise last_error
    raise OSError(errno.EHOSTUNREACH, f"could not resolve {host!r}")


# --------------------------------------------------------------------------- #
# Redundant multi-path transport
# --------------------------------------------------------------------------- #
class _Path:
    """One physical carrier (Bluetooth or Wi-Fi) inside a redundant link."""

    def __init__(self, label: str, transport: Transport) -> None:
        self.label = label
        self.transport = transport
        self.alive = True
        self.lock = threading.Lock()
        self.send_queue: queue.Queue[bytes] = queue.Queue(maxsize=512)

    def is_alive(self) -> bool:
        with self.lock:
            return self.alive

    def mark_dead(self) -> bool:
        with self.lock:
            if not self.alive:
                return False
            self.alive = False
        try:
            self.transport.close()
        except Exception:
            pass
        return True


class RedundantTransport:
    """Send every frame over all available paths; apply each peer frame once.

    Every outgoing application frame is tagged with a sequence number and sent
    on every live carrier. The first copy to arrive is applied; later copies
    (and stale frames from a slower carrier) are dropped. If one carrier dies,
    the session continues over the remaining one.
    """

    def __init__(self, paths: list[tuple[str, Transport]], *,
                 on_log=None, on_paths=None) -> None:
        if not paths:
            raise ValueError("at least one transport is required")
        self._paths = [_Path(label, t) for label, t in paths]
        self._queue: queue.Queue[tuple[int, bytes]] = queue.Queue()
        self._send_lock = threading.Lock()
        self._recv_lock = threading.Lock()
        self._send_seq = 0
        self._last_recv_seq = -1
        self._closed = False
        self._on_log = on_log
        self._on_paths = on_paths
        self._threads: list[threading.Thread] = []
        for path in self._paths:
            self._start_path(path)

    def _log(self, msg: str) -> None:
        if self._on_log is not None:
            try:
                self._on_log(msg)
            except Exception:
                pass

    def _start_path(self, path: _Path) -> None:
        for target, name in ((self._sender_loop, "send"),
                             (self._reader_loop, "recv")):
            thread = threading.Thread(
                target=target, args=(path,), daemon=True,
                name=f"btkvm-{path.label.lower().replace(' ', '-')}-{name}",
            )
            self._threads.append(thread)
            thread.start()

    def add_path(self, label: str, path_transport: Transport) -> bool:
        """Attach a newly re-established carrier without interrupting the session."""
        with self._send_lock:
            if self._closed:
                path_transport.close()
                return False
            if any(p.label == label and p.is_alive() for p in self._paths):
                path_transport.close()
                return False
            path = _Path(label, path_transport)
            self._paths.append(path)
            self._start_path(path)
        self._log(f"{label} link restored")
        self._notify_paths()
        return True

    def live_labels(self) -> list[str]:
        labels = [p.label for p in list(self._paths) if p.is_alive()]
        order = {"Bluetooth": 0, "Wi-Fi": 1}
        return sorted(labels, key=lambda label: (order.get(label, 99), label))

    def _notify_paths(self) -> None:
        if self._on_paths is None or self._closed:
            return
        try:
            self._on_paths(self.live_labels())
        except Exception:
            pass

    def _all_dead(self) -> bool:
        return not any(p.is_alive() for p in self._paths)

    def _lost_message(self, label: str) -> str:
        live = [p.label for p in self._paths if p.is_alive()]
        if live:
            return f"{label} link lost; continuing on {' + '.join(live)}"
        return f"{label} link lost; no carriers left"

    def send_frame(self, frame: bytes) -> None:
        with self._send_lock:
            if self._closed:
                raise TransportClosed()
            seq = self._send_seq
            self._send_seq += 1
            wrapped = proto.data(seq, frame)
            queued = False
            for path in self._paths:
                if not path.is_alive():
                    continue
                try:
                    path.send_queue.put_nowait(wrapped)
                    queued = True
                except queue.Full:
                    if path.mark_dead():
                        self._log(
                            f"{path.label} link is congested; dropping that path")
            if not queued:
                raise TransportClosed()

    def recv_frame(self, timeout: float | None = None) -> tuple[int, bytes] | None:
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            if self._closed:
                raise TransportClosed()
            if self._all_dead() and self._queue.empty():
                raise TransportClosed()
            wait = 0.2
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    if self._queue.empty():
                        return None
                    remaining = 0.0
                wait = min(wait, max(0.0, remaining))
            try:
                return self._queue.get(timeout=wait)
            except queue.Empty:
                if deadline is not None and time.monotonic() >= deadline:
                    return None
                if self._all_dead() and self._queue.empty():
                    raise TransportClosed()

    def _sender_loop(self, path: _Path) -> None:
        try:
            while not self._closed and path.is_alive():
                try:
                    frame = path.send_queue.get(timeout=0.2)
                except queue.Empty:
                    continue
                if frame is None:
                    break
                try:
                    path.transport.send_frame(frame)
                except (TransportClosed, OSError):
                    was_alive = path.mark_dead()
                    if was_alive and not self._closed:
                        self._log(self._lost_message(path.label))
                        self._notify_paths()
                    break
        except Exception as ex:
            path.mark_dead()
            if not self._closed:
                self._log(f"{path.label} sender failed: {ex}")
        finally:
            path.mark_dead()

    def _reader_loop(self, path: _Path) -> None:
        try:
            while not self._closed and path.is_alive():
                try:
                    outer = path.transport.recv_frame(timeout=0.2)
                except TransportClosed:
                    was_alive = path.mark_dead()
                    if was_alive and not self._closed:
                        self._log(self._lost_message(path.label))
                        self._notify_paths()
                    break
                except proto.ProtocolError as ex:
                    path.mark_dead()
                    self._log(f"{path.label} protocol error: {ex}")
                    break
                if outer is None:
                    continue
                typ, payload = outer
                if typ != proto.DATA:
                    path.mark_dead()
                    self._log(f"{path.label}: unexpected frame type {typ}")
                    break
                try:
                    seq, inner = proto.unpack_data(payload)
                    frames = proto.FrameParser().feed(inner)
                except proto.ProtocolError as ex:
                    path.mark_dead()
                    self._log(f"{path.label}: bad redundant frame: {ex}")
                    break
                if len(frames) != 1:
                    path.mark_dead()
                    self._log(f"{path.label}: bad redundant frame count")
                    break
                with self._recv_lock:
                    if seq <= self._last_recv_seq:
                        continue
                    self._last_recv_seq = seq
                    self._queue.put(frames[0])
        except Exception as ex:
            path.mark_dead()
            if not self._closed:
                self._log(f"{path.label} reader failed: {ex}")
        finally:
            path.mark_dead()

    def close(self) -> None:
        with self._send_lock:
            if self._closed:
                return
            self._closed = True
        for path in self._paths:
            path.mark_dead()
            try:
                path.send_queue.put_nowait(None)
            except queue.Full:
                pass
        current = threading.current_thread()
        deadline = time.monotonic() + 0.3
        for thread in self._threads:
            if thread is current:
                continue
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            thread.join(timeout=remaining)
