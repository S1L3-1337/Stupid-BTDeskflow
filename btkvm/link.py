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


def local_lan_ip() -> str:
    """Best-effort primary IPv4 address (no packets are sent)."""
    for target in (("192.0.2.1", 9), ("8.8.8.8", 80)):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.connect(target)
                ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
        except OSError:
            pass
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    return ""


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
        self.wifi_ip = (
            cfg.wifi_host
            if cfg.role == "serve"
            and cfg.wifi_host not in ("", "0.0.0.0", "::")
            else local_lan_ip()
        )
        self.info["wifi_ip"] = self.wifi_ip
        self.info["wifi_port"] = cfg.wifi_port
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
        self._active_transport = None
        self._active_session = ""
        self._peer_wifi_host = ""
        self._peer_wifi_port = cfg.wifi_port
        self._peer_paths: list[str] = []
        self._retry_count: dict[str, int] = {}
        self._maintenance_thread: threading.Thread | None = None
        self._maintenance_stop = threading.Event()
        self._attach_workers: dict[str, tuple[threading.Thread, threading.Event]] = {}
        self._retry_log_at: dict[str, float] = {}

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
                    reachable = self.wifi_ip or bind_host
                    self._log(
                        f"Listening for Wi-Fi on {bind_host}:"
                        f"{self.cfg.wifi_port} "
                        f"(peer can use {reachable}:{self.cfg.wifi_port})…")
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

    def _launch_accept_worker(self, label: str, srv: socket.socket,
                              stop: threading.Event, cancel: _CancelAll,
                              results: queue.Queue) -> threading.Thread:
        """Start an accept worker and remember it so we never run two for one label."""

        def run() -> None:
            try:
                self._accept_worker(label, srv, stop, cancel, results)
            finally:
                with self._lock:
                    current = self._attach_workers.get(label)
                    if current is not None and current[0] is threading.current_thread():
                        self._attach_workers.pop(label, None)

        thread = threading.Thread(target=run, daemon=True,
                                  name=f"btkvm-accept-{label.lower()}")
        with self._lock:
            self._attach_workers[label] = (thread, stop)
        thread.start()
        return thread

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
                if stop.is_set() or cancel.is_set():
                    # A late connection must not be consumed and killed here;
                    # the maintenance worker will take the next one.
                    try:
                        sock.close()
                    except OSError:
                        pass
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
            result = self._open_server()
        else:
            self.session_id = secrets.token_hex(8)
            self.info["session"] = self.session_id
            initial = list(self.path_labels)
            if self.cfg.use_bt and self.cfg.use_wifi and not self.cfg.wifi_host:
                # Discover the server's Wi-Fi address after Bluetooth connects.
                initial = [label for label in initial if label != "Wi-Fi"]
            self.info["paths"] = initial
            result = self._open_client(initial)
        trans, peer, labels = result
        self._active_transport = trans
        if self.cfg.role == "serve":
            self._active_session = str(peer.get("session", ""))
        else:
            self._active_session = self.session_id
            self.info["paths"] = list(self.path_labels)
        peer_paths = peer.get("paths")
        if isinstance(peer_paths, list) and peer_paths:
            self._peer_paths = [str(x) for x in peer_paths]
        peer_ip = str(peer.get("wifi_ip", "") or "")
        if peer_ip:
            self._peer_wifi_host = peer_ip
        try:
            self._peer_wifi_port = int(peer.get("wifi_port",
                                                self.cfg.wifi_port))
        except (TypeError, ValueError):
            self._peer_wifi_port = self.cfg.wifi_port
        self._start_maintenance(trans)
        return result

    def _open_server(self):
        listeners = self._ensure_listeners()
        results: queue.Queue = queue.Queue()
        stop = threading.Event()
        cancel = _CancelAll(self.cancel, stop, self._abort)
        workers = []
        for label, srv in listeners:
            workers.append(
                self._launch_accept_worker(label, srv, stop, cancel, results))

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

        # Give the initial accept workers a moment to notice `stop` so they
        # cannot steal the connection the maintenance worker is waiting for.
        for worker in workers:
            worker.join(timeout=0.6)
        while True:
            try:
                _label, late, _peer, _err = results.get_nowait()
            except queue.Empty:
                break
            if late is not None:
                try:
                    late.close()
                except Exception:
                    pass

        by_label = {label: (trans, peer)
                    for label, trans, peer in successes}
        labels = [lbl for lbl in self.path_labels if lbl in by_label]
        ordered = [(lbl, by_label[lbl][0]) for lbl in labels]
        peer = by_label[labels[0]][1]
        return (transport.RedundantTransport(
                    ordered, on_log=self._log, on_paths=self.on_paths),
                peer, labels)

    def _open_client(self, initial_labels: list[str]):
        if not initial_labels:
            raise LinkError("select Bluetooth, Wi-Fi, or both")
        if ("Wi-Fi" in initial_labels and self.cfg.use_wifi
                and not self.cfg.wifi_host):
            raise LinkError("enter the other computer's Wi-Fi address")
        results: queue.Queue = queue.Queue()
        stop = threading.Event()
        cancel = _CancelAll(self.cancel, stop, self._abort)
        if "Bluetooth" in initial_labels:
            threading.Thread(
                target=self._connect_worker,
                args=("Bluetooth", stop, cancel, results),
                daemon=True, name="btkvm-connect-bluetooth",
            ).start()
        if "Wi-Fi" in initial_labels:
            threading.Thread(
                target=self._connect_worker,
                args=("Wi-Fi", stop, cancel, results),
                daemon=True, name="btkvm-connect-wifi",
            ).start()

        successes, errors = self._collect(
            results, len(initial_labels), stop, use_peer_paths=True)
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

    # -- live carrier maintenance ------------------------------------------
    def _start_maintenance(self, rt) -> None:
        self._maintenance_stop.set()
        stop = threading.Event()
        self._maintenance_stop = stop
        thread = threading.Thread(
            target=self._maintain, args=(rt, stop), daemon=True,
            name="btkvm-link-maintenance")
        self._maintenance_thread = thread
        thread.start()

    def _retry_log(self, key: str, message: str, interval: float = 5.0) -> None:
        now = time.monotonic()
        last = self._retry_log_at.get(key, 0.0)
        if now - last >= interval:
            self._retry_log_at[key] = now
            self._log(message)

    def _retry_failed(self, label: str, where: str, ex: Exception) -> None:
        count = self._retry_count.get(label, 0) + 1
        self._retry_count[label] = count
        self._retry_log(f"{label}-err", f"{label} reconnect failed: {ex}")
        if count in (3, 10, 30):
            self._log(
                f"{label} is still unreachable after ~{count} attempts "
                f"({where}). Check that the other machine is listening there "
                "and that its firewall allows it.")

    def _maintain(self, rt, stop: threading.Event) -> None:
        while (not stop.is_set() and not self.cancel.is_set()
               and not self._abort.is_set() and not self._closed
               and not getattr(rt, "_closed", True)):
            live = set(rt.live_labels())
            if not live:
                return
            for label in self.path_labels:
                if label in live:
                    continue
                if self.cfg.role == "serve":
                    self._ensure_listeners()
                    srv = self.listeners.get(label)
                    if srv is not None:
                        self._start_attach_worker(label, srv, rt)
                    continue
                if label == "Bluetooth":
                    host = self.cfg.bt_mac
                    if not host:
                        continue
                else:
                    host = self.cfg.wifi_host or self._peer_wifi_host
                    if not host:
                        self._retry_log(
                            "Wi-Fi-addr",
                            "Wi-Fi address not discovered yet; waiting for "
                            "an active Bluetooth link", interval=20.0)
                        continue
                if self._peer_paths and label not in self._peer_paths:
                    self._retry_log(
                        f"{label}-skip",
                        f"The other machine does not offer {label}; not "
                        "retrying it", interval=60.0)
                    continue
                where = (f"{host}:{self._peer_wifi_port}"
                         if label == "Wi-Fi"
                         else f"{host} channel {self.cfg.bt_channel}")
                self._retry_log(
                    f"{label}-try",
                    f"Trying to restore the {label} link to {where}…")
                self._attach_client_path(label, rt, where)
            if self.cancel.wait(1.0):
                return
            if self._abort.wait(0.1):
                return

    def _start_attach_worker(self, label: str, srv: socket.socket, rt) -> None:
        with self._lock:
            existing = self._attach_workers.get(label)
            if existing is not None and existing[0].is_alive():
                return
            stop = threading.Event()

            def run(srv=srv, rt=rt, stop=stop, label=label) -> None:
                try:
                    self._attach_accept_worker(label, srv, rt, stop)
                finally:
                    with self._lock:
                        current = self._attach_workers.get(label)
                        if current is not None and current[0] is threading.current_thread():
                            self._attach_workers.pop(label, None)

            thread = threading.Thread(
                target=run, daemon=True,
                name=f"btkvm-reattach-{label.lower()}")
            self._attach_workers[label] = (thread, stop)
            thread.start()

    def _attach_accept_worker(self, label: str, srv: socket.socket,
                              rt, stop: threading.Event) -> None:
        cancel = _CancelAll(self.cancel, stop, self._abort)
        try:
            while not stop.is_set() and not cancel.is_set() and not rt._closed:
                try:
                    srv.settimeout(0.4)
                    sock, _addr = srv.accept()
                except socket.timeout:
                    continue
                except OSError:
                    self._drop_listener(label)
                    return
                trans = None
                try:
                    sock.settimeout(None)
                    trans = transport.Transport(sock)
                    peer = handshake(trans, self.info, True, cancel=cancel,
                                     timeout=SERVER_HANDSHAKE_TIMEOUT)
                    if str(peer.get("session", "")) != self._active_session:
                        trans.close()
                        trans = None
                        self._log(f"{label}: rejected reconnect from a "
                                  "different session")
                        continue
                    if rt.add_path(label, trans):
                        trans = None
                        return
                    trans.close()
                    trans = None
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
                    self._retry_log(
                        f"{label}-srv-err",
                        f"{label}: reconnect attempt failed ({ex})")
        finally:
            with self._lock:
                current = self._attach_workers.get(label)
                if current is not None and current[0] is threading.current_thread():
                    self._attach_workers.pop(label, None)

    def _attach_client_path(self, label: str, rt, where: str = "") -> None:
        stop = threading.Event()
        cancel = _CancelAll(self.cancel, stop, self._abort)
        sock = None
        trans = None
        try:
            if label == "Bluetooth":
                sock = transport.connect_rfcomm(
                    self.cfg.bt_mac, self.cfg.bt_channel, cancel=cancel)
            else:
                host = self.cfg.wifi_host or self._peer_wifi_host
                sock = transport.connect_tcp(
                    host, self._peer_wifi_port,
                    timeout=WIFI_CONNECT_TIMEOUT, cancel=cancel)
            sock.settimeout(None)
            trans = transport.Transport(sock)
            peer = handshake(trans, self.info, False, cancel=cancel)
            if rt.add_path(label, trans):
                trans = None
                self._retry_count.pop(label, None)
            else:
                trans.close()
                trans = None
        except BaseException as ex:
            if trans is not None:
                trans.close()
            elif sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
            if not cancel.is_set():
                self._retry_failed(label, where or label, ex)
        finally:
            stop.set()

    def retry_now(self, label: str) -> None:
        """Manually ask for a carrier to be (re)established right now."""
        rt = self._active_transport
        if rt is None or self._closed or self._abort.is_set():
            return
        if label in rt.live_labels():
            return
        if self.cfg.role == "serve":
            self._ensure_listeners()
            srv = self.listeners.get(label)
            if srv is not None:
                self._start_attach_worker(label, srv, rt)
        elif label == "Wi-Fi":
            host = self.cfg.wifi_host or self._peer_wifi_host
            if host:
                self._attach_client_path(label, rt)
        elif label == "Bluetooth" and self.cfg.bt_mac:
            self._attach_client_path(label, rt)

    def close(self) -> None:
        self._abort.set()
        self._maintenance_stop.set()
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