"""Open Bluetooth and/or Wi-Fi carriers and combine them into one link."""
from __future__ import annotations

import queue
import secrets
import socket
import threading
import time
from dataclasses import dataclass
from typing import Callable

from . import transport
from .session import handshake

DEFAULT_WIFI_PORT = 24801
PATH_GRACE = 4.0          # wait for a slow second carrier
WIFI_CONNECT_TIMEOUT = 4.0
SERVER_HANDSHAKE_TIMEOUT = 8.0


class LinkError(Exception):
    pass


def parse_wifi_address(value: str,
                       default_port: int = DEFAULT_WIFI_PORT) -> tuple[str, int]:
    """Parse HOST, HOST:PORT, PORT or [IPv6]:PORT without guessing."""
    value = (value or "").strip()
    if not value:
        return "", default_port
    if value.isdigit():
        port = int(value)
        if not 1 <= port <= 65535:
            raise ValueError("Wi-Fi port must be between 1 and 65535")
        return "", port
    host = ""
    port = default_port
    if value.startswith("["):
        end = value.find("]")
        if end < 0:
            raise ValueError("IPv6 addresses must look like [addr]:port")
        host = value[1:end]
        tail = value[end + 1:]
        if tail:
            if not tail.startswith(":") or not tail[1:].isdigit():
                raise ValueError("bad port after IPv6 address")
            port = int(tail[1:])
    elif value.count(":") == 1:
        host, port_text = value.rsplit(":", 1)
        if not host or not port_text.isdigit():
            raise ValueError("use HOST[:PORT] with a numeric port")
        port = int(port_text)
    elif ":" in value:
        raise ValueError("IPv6 addresses must be bracketed, e.g. [fe80::1]:24801")
    else:
        host = value
    if not host:
        raise ValueError("host cannot be empty")
    if not 1 <= port <= 65535:
        raise ValueError("Wi-Fi port must be between 1 and 65535")
    return host, port


class _CancelAll:
    """Cancel helper that aborts when any of several events is set."""

    def __init__(self, *events) -> None:
        self.events = [e for e in events if e is not None]

    def is_set(self) -> bool:
        return any(e.is_set() for e in self.events)


@dataclass
class LinkConfig:
    role: str                     # "serve" | "connect"
    bt_mac: str = ""
    bt_channel: int = 12
    use_bt: bool = True
    use_wifi: bool = False
    wifi_host: str = ""           # client target, or server bind address
    wifi_port: int = DEFAULT_WIFI_PORT


class LinkManager:
    """Create a redundant link made of up to two carriers.

    Server listeners are kept open across reconnects, so a peer can attach
    again without waiting for an RFCOMM channel or TCP port to be rebound.
    """

    def __init__(self, cfg: LinkConfig, info: dict, cancel,
                 on_log: Callable[[str], None] | None = None,
                 on_paths: Callable[[list[str]], None] | None = None) -> None:
        self.cfg = cfg
        self.info = dict(info)
        self.path_labels = self._path_labels()
        self.info["paths"] = list(self.path_labels)
        self.session_id = secrets.token_hex(8) if cfg.role == "connect" else ""
        if self.session_id:
            self.info["session"] = self.session_id
        self.cancel = cancel
        self.on_log = on_log
        self.on_paths = on_paths
        self.listeners: dict[str, socket.socket] = {}
        self.listener_errors: dict[str, Exception] = {}
        self._closed = False
        self._abort = threading.Event()
        self._lock = threading.Lock()

    @staticmethod
    def _path_labels_for(use_bt: bool, use_wifi: bool) -> list[str]:
        labels = []
        if use_bt:
            labels.append("Bluetooth")
        if use_wifi:
            labels.append("Wi-Fi")
        return labels

    def _path_labels(self) -> list[str]:
        return self._path_labels_for(self.cfg.use_bt, self.cfg.use_wifi)

    def _log(self, message: str) -> None:
        if self.on_log is not None:
            try:
                self.on_log(message)
            except Exception:
                pass

    # -- server listeners ---------------------------------------------------
    def _ensure_listeners(self) -> list[tuple[str, socket.socket]]:
        if self.cfg.role != "serve":
            return []
        with self._lock:
            if self._closed:
                raise ConnectionAbortedError("link closed")
            if self.cfg.use_bt and "Bluetooth" not in self.listeners:
                try:
                    srv = transport.listen_rfcomm(self.cfg.bt_channel)
                    srv.settimeout(0.4)
                    self.listeners["Bluetooth"] = srv
                    self._log(
                        f"Listening for Bluetooth RFCOMM channel "
                        f"{self.cfg.bt_channel}…")
                except Exception as ex:
                    self.listener_errors["Bluetooth"] = ex
                    self._log(f"Bluetooth listener unavailable: {ex}")
            if self.cfg.use_wifi and "Wi-Fi" not in self.listeners:
                bind_host = self.cfg.wifi_host or "0.0.0.0"
                try:
                    srv = transport.listen_tcp(bind_host, self.cfg.wifi_port)
                    srv.settimeout(0.4)
                    self.listeners["Wi-Fi"] = srv
                    self._log(
                        f"Listening for Wi-Fi on {bind_host}:"
                        f"{self.cfg.wifi_port}…")
                except Exception as ex:
                    self.listener_errors["Wi-Fi"] = ex
                    self._log(f"Wi-Fi listener unavailable: {ex}")
            if not self.listeners:
                errors = list(self.listener_errors.values())
                if errors:
                    raise LinkError(f"no link listeners available: {errors[0]}")
                raise LinkError("no link listeners configured")
            self.info["paths"] = [
                label for label in self.path_labels
                if label in self.listeners
            ]
            return list(self.listeners.items())

    def _drop_listener(self, label: str) -> None:
        with self._lock:
            srv = self.listeners.pop(label, None)
        if srv is not None:
            try:
                srv.close()
            except OSError:
                pass

    @staticmethod
    def _put_result(results, label, trans, peer, error) -> None:
        results.put((label, trans, peer, error))

    def _accept_worker(self, label: str, srv: socket.socket,
                       stop: threading.Event, cancel: _CancelAll,
                       results: queue.Queue) -> None:
        while not stop.is_set() and not cancel.is_set():
            sock = None
            trans = None
            try:
                try:
                    sock, _addr = srv.accept()
                except socket.timeout:
                    continue
                except OSError as ex:
                    self._drop_listener(label)
                    if not stop.is_set() and not cancel.is_set():
                        self._put_result(results, label, None, None, ex)
                    return
                sock.settimeout(None)
                trans = transport.Transport(sock)
                peer = handshake(trans, self.info, True, cancel=cancel,
                                 timeout=SERVER_HANDSHAKE_TIMEOUT)
                self._put_result(results, label, trans, peer, None)
                return
            except BaseException as ex:
                if trans is not None:
                    trans.close()
                elif sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass
                if stop.is_set() or cancel.is_set():
                    return
                self._log(f"{label}: rejected connection ({ex})")
                # Keep accepting on this listener; a scanner must not steal it.

    def _connect_worker(self, label: str, stop: threading.Event,
                        cancel: _CancelAll, results: queue.Queue) -> None:
        sock = None
        trans = None
        try:
            if label == "Bluetooth":
                sock = transport.connect_rfcomm(
                    self.cfg.bt_mac, self.cfg.bt_channel, cancel=cancel)
            else:
                sock = transport.connect_tcp(
                    self.cfg.wifi_host, self.cfg.wifi_port,
                    timeout=WIFI_CONNECT_TIMEOUT, cancel=cancel)
            sock.settimeout(None)
            trans = transport.Transport(sock)
            peer = handshake(trans, self.info, False, cancel=cancel)
            self._put_result(results, label, trans, peer, None)
        except BaseException as ex:
            if trans is not None:
                trans.close()
            elif sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
            if not stop.is_set() and not cancel.is_set():
                self._put_result(results, label, None, None, ex)

    def _collect(self, results: queue.Queue, expected: int,
                 stop: threading.Event, *,
                 use_peer_paths: bool = False,
                 require_session: bool = False,
                 ) -> tuple[list[tuple[str, object, dict]],
                            list[tuple[str, Exception]]]:
        successes: list[tuple[str, object, dict]] = []
        errors: list[tuple[str, Exception]] = []
        session_id: str | None = None
        pending = expected
        first_at: float | None = None
        while True:
            if self.cancel.is_set() or self._abort.is_set() or self._closed:
                stop.set()
                self._close_pending(results, successes)
                raise ConnectionAbortedError("link closed")
            deadline = None if first_at is None else first_at + PATH_GRACE
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                timeout = min(0.2, max(0.01, remaining))
            else:
                timeout = 0.2
            try:
                label, trans, peer, error = results.get(timeout=timeout)
            except queue.Empty:
                if first_at is None:
                    continue
                if time.monotonic() >= first_at + PATH_GRACE:
                    break
                continue
            pending -= 1
            if trans is not None:
                if require_session:
                    got_session = peer.get("session") if isinstance(peer, dict) else None
                    if not got_session:
                        trans.close()
                        errors.append((label, LinkError("peer did not present a session")))
                        if pending == 0:
                            break
                        continue
                    if session_id is None:
                        session_id = str(got_session)
                    elif str(got_session) != session_id:
                        trans.close()
                        errors.append((label, LinkError("peer session mismatch")))
                        if pending == 0:
                            break
                        continue
                successes.append((label, trans, peer))
                if first_at is None:
                    first_at = time.monotonic()
                if use_peer_paths:
                    requested = peer.get("paths") if isinstance(peer, dict) else None
                    if isinstance(requested, list) and requested:
                        expected = max(1, min(expected, len(requested)))
                if len(successes) >= expected:
                    break
            elif error is not None:
                errors.append((label, error))
                if not successes and pending == 0:
                    break
            if pending == 0:
                break
        stop.set()
        return successes, errors

    @staticmethod
    def _close_pending(results: queue.Queue,
                       successes: list[tuple[str, object, dict]]) -> None:
        for _label, trans, _peer in successes:
            try:
                trans.close()
            except Exception:
                pass
        while True:
            try:
                _label, trans, _peer, _err = results.get_nowait()
            except queue.Empty:
                break
            if trans is not None:
                try:
                    trans.close()
                except Exception:
                    pass

    # -- public API ---------------------------------------------------------
    def open(self):
        if self._closed:
            raise ConnectionAbortedError("link closed")
        if self.cfg.role == "serve":
            return self._open_server()
        self.session_id = secrets.token_hex(8)
        self.info["session"] = self.session_id
        return self._open_client()

    def _open_server(self):
        listeners = self._ensure_listeners()
        results: queue.Queue = queue.Queue()
        stop = threading.Event()
        cancel = _CancelAll(self.cancel, stop, self._abort)
        for label, srv in listeners:
            threading.Thread(
                target=self._accept_worker,
                args=(label, srv, stop, cancel, results),
                daemon=True, name=f"btkvm-accept-{label.lower()}",
            ).start()

        # The first peer tells us how many carriers the client requested.
        expected = len(listeners)
        successes, errors = self._collect(
            results, expected, stop, use_peer_paths=True,
            require_session=True)
        if not successes:
            if self.cancel.is_set() or self._closed:
                raise ConnectionAbortedError("link closed")
            first = errors[0][1] if errors else None
            raise LinkError(f"no peer connected: {first}" if first
                            else "no peer connected")

        by_label = {label: (trans, peer)
                    for label, trans, peer in successes}
        labels = [lbl for lbl in self.path_labels if lbl in by_label]
        ordered = [(lbl, by_label[lbl][0]) for lbl in labels]
        peer = by_label[labels[0]][1]
        return (transport.RedundantTransport(
                    ordered, on_log=self._log, on_paths=self.on_paths),
                peer, labels)

    def _open_client(self):
        if not self.cfg.use_bt and not self.cfg.use_wifi:
            raise LinkError("select Bluetooth, Wi-Fi, or both")
        if self.cfg.use_wifi and not self.cfg.wifi_host:
            raise LinkError("enter the other computer's Wi-Fi address")
        results: queue.Queue = queue.Queue()
        stop = threading.Event()
        cancel = _CancelAll(self.cancel, stop, self._abort)
        if self.cfg.use_bt:
            threading.Thread(
                target=self._connect_worker,
                args=("Bluetooth", stop, cancel, results),
                daemon=True, name="btkvm-connect-bluetooth",
            ).start()
        if self.cfg.use_wifi:
            threading.Thread(
                target=self._connect_worker,
                args=("Wi-Fi", stop, cancel, results),
                daemon=True, name="btkvm-connect-wifi",
            ).start()

        successes, errors = self._collect(
            results, len(self.path_labels), stop, use_peer_paths=True)
        if not successes:
            if self.cancel.is_set() or self._closed:
                raise ConnectionAbortedError("link closed")
            first = errors[0][1] if errors else None
            raise LinkError(f"could not connect: {first}" if first
                            else "could not connect")
        by_label = {label: (trans, peer)
                    for label, trans, peer in successes}
        labels = [lbl for lbl in self.path_labels if lbl in by_label]
        ordered = [(lbl, by_label[lbl][0]) for lbl in labels]
        peer = by_label[labels[0]][1]
        return (transport.RedundantTransport(
                    ordered, on_log=self._log, on_paths=self.on_paths),
                peer, labels)

    def close(self) -> None:
        self._abort.set()
        with self._lock:
            if self._closed:
                return
            self._closed = True
            listeners = list(self.listeners.values())
            self.listeners.clear()
        for srv in listeners:
            try:
                srv.close()
            except OSError:
                pass