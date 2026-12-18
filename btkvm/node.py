"""The symmetric KVM node: capture locally, exchange events, inject remotely."""
from __future__ import annotations

import select
import struct
import threading
import time

from evdev import ecodes as e

from . import proto
from .edge import (
    DEFAULT_EDGE_DELAY_MS, DEFAULT_EDGE_PUSH,
    EdgeTracker, RemoteCursor, entry_point,
)
from .transport import TransportClosed

HOTKEY_CTRL = {e.KEY_LEFTCTRL, e.KEY_RIGHTCTRL}
HOTKEY_ALT = {e.KEY_LEFTALT, e.KEY_RIGHTALT}
HOTKEY_KEY = e.KEY_Q

FLUSH_INTERVAL = 0.004  # 4 ms pointer coalescing (250 Hz)
PING_INTERVAL = 2.0


def _clamp16(n: int) -> int:
    return max(-32768, min(32767, n))


class Node:
    def __init__(self, transport, info, peer_info, virtual, local, *,
                 edge: str | None = None,
                 edge_delay_ms: int = DEFAULT_EDGE_DELAY_MS,
                 edge_push: int = DEFAULT_EDGE_PUSH,
                 quiet: bool = False,
                 on_log=None, on_state=None, on_rtt=None) -> None:
        self.t = transport
        self.peer_name = str(peer_info.get("name", "peer"))
        self.peer_w = int(peer_info["w"])
        self.peer_h = int(peer_info["h"])
        self.w = int(info["w"])
        self.h = int(info["h"])
        self.virtual = virtual
        self.local = local
        self.edge = edge
        self.edge_delay_ms = max(0, int(edge_delay_ms))
        self.edge_push = max(0, int(edge_push))
        self.quiet = quiet
        self.on_log = on_log
        self.on_state = on_state
        self.on_rtt = on_rtt

        self.tracker = (
            EdgeTracker(self.w, self.h, edge,
                        delay_ms=self.edge_delay_ms, push=self.edge_push)
            if edge else None
        )
        self.remote: RemoteCursor | None = None

        self.lock = threading.RLock()
        self.send_lock = threading.Lock()
        self.state = "idle"  # idle | sending | receiving
        self.stop = threading.Event()

        self.down: set[int] = set()          # physical keys currently down
        self.hotkey_latched = False
        self.pressed_keys: set[int] = set()  # keys we told the peer are down
        self.pressed_btns: set[int] = set()

        self.pend_dx = 0
        self.pend_dy = 0
        self.pend_v = 0
        self.pend_h = 0
        self.last_flush = time.monotonic()
        self.rtt_ms: int | None = None
        self.reader: threading.Thread | None = None
        self._closed = False

    # -- logging ------------------------------------------------------------
    def log(self, msg: str) -> None:
        if not self.quiet:
            print(f"btkvm: {msg}", flush=True)
        if self.on_log is not None:
            self.on_log(msg)

    # -- sending ------------------------------------------------------------
    def send(self, frame: bytes) -> None:
        with self.send_lock:
            try:
                self.t.send_frame(frame)
            except (TransportClosed, OSError):
                self.stop.set()

    # -- state transitions --------------------------------------------------
    def _change_state(self, state: str) -> None:
        with self.lock:
            old = self.state
            if old == state:
                return
            self.state = state
            if state == "idle":
                self.local.set_grabbed(False)
                self.remote = None
            else:
                self.local.set_grabbed(True)
            if state == "sending":
                self.log(f"sending to {self.peer_name}")
            elif state == "receiving":
                self.log(f"receiving from {self.peer_name}  (Ctrl+Alt+Q to take back)")
            else:
                self.log("idle (local)")
            if self.on_state is not None:
                self.on_state(state)

    def _start_sending(self) -> None:
        with self.lock:
            if self.state != "idle":
                return
            self.pressed_keys.clear()
            self.pressed_btns.clear()
            self.pend_dx = self.pend_dy = self.pend_v = self.pend_h = 0
            if self.edge and self.tracker is not None:
                side, ex, ey = entry_point(
                    self.edge, self.tracker.fx(), self.tracker.fy(),
                    self.peer_w, self.peer_h,
                )
                self.remote = RemoteCursor(
                    self.peer_w, self.peer_h, side, ex, ey,
                    delay_ms=self.edge_delay_ms, push=self.edge_push,
                )
            else:
                self.remote = None
            self._change_state("sending")
            self.send(proto.acquire())
            if self.remote is not None:
                # Relative injection cannot place the peer's cursor directly.
                # Push it to the edge we are entering from so the real cursor
                # matches RemoteCursor's entry position (and the return edge).
                big = 32767
                wx = big if self.edge == "left" else -big if self.edge == "right" else 0
                wy = big if self.edge == "top" else -big if self.edge == "bottom" else 0
                self.send(proto.move(wx, wy))

    def _stop_sending(self, notify: bool = True) -> None:
        with self.lock:
            if self.state != "sending":
                return
            # release anything the peer still thinks is held, or keys stick
            for code in list(self.pressed_keys):
                self.send(proto.key(code, 0))
            for code in list(self.pressed_btns):
                self.send(proto.btn(code, 0))
            self.pressed_keys.clear()
            self.pressed_btns.clear()
            if self.tracker is not None:
                self.tracker.snap_to_edge()
            if notify:
                self.send(proto.release())
            self._change_state("idle")

    def _hotkey(self) -> None:
        with self.lock:
            if self.state == "idle":
                self._start_sending()
            elif self.state == "sending":
                self._stop_sending()
            elif self.state == "receiving":
                self.send(proto.release())
                self._change_state("idle")

    def toggle_control(self) -> None:
        """Same action as Ctrl+Alt+Q; safe to call from another thread."""
        self._hotkey()

    # -- local input --------------------------------------------------------
    def _handle_key(self, code: int, value: int) -> None:
        if value == 1:
            self.down.add(code)
        elif value == 0:
            self.down.discard(code)

        if (code == HOTKEY_KEY and value == 1
                and (self.down & HOTKEY_CTRL) and (self.down & HOTKEY_ALT)):
            self.hotkey_latched = True
            self._hotkey()
            return
        if self.hotkey_latched:
            if value == 0:
                self.hotkey_latched = False
            return

        if self.state == "sending":
            if value == 0 and code not in self.pressed_keys:
                return  # never forwarded the press (e.g. hotkey modifier release)
            self.send(proto.key(code, value))
            if value == 1:
                self.pressed_keys.add(code)
            elif value == 0:
                self.pressed_keys.discard(code)

    def _on_btn(self, code: int, value: int) -> None:
        if self.state == "sending":
            self.send(proto.btn(code, value))
            if value == 1:
                self.pressed_btns.add(code)
            elif value == 0:
                self.pressed_btns.discard(code)

    def _flush(self) -> None:
        with self.lock:
            now = time.monotonic()
            dx, dy = self.pend_dx, self.pend_dy
            v, h = self.pend_v, self.pend_h
            self.pend_dx = self.pend_dy = self.pend_v = self.pend_h = 0

            if self.state == "sending":
                if dx or dy:
                    if self.remote is not None and self.remote.on_move(dx, dy, now):
                        self._stop_sending()
                    else:
                        self.send(proto.move(_clamp16(dx), _clamp16(dy)))
                elif self.remote is not None and self.remote.tick(now):
                    self._stop_sending()
                if v or h:
                    self.send(proto.scroll(_clamp16(v), _clamp16(h)))
            elif self.state == "idle" and self.tracker is not None:
                if dx or dy:
                    if self.tracker.on_move(dx, dy, now):
                        self._start_sending()
                elif self.tracker.tick(now):
                    self._start_sending()

    # -- network ------------------------------------------------------------
    def _dispatch(self, typ: int, payload: bytes) -> None:
        if typ == proto.MOVE:
            dx, dy = proto.unpack_move(payload)
            self.virtual.move(dx, dy)
        elif typ == proto.KEY:
            code, value = proto.unpack_key(payload)
            self.virtual.key(code, value)
        elif typ == proto.BTN:
            code, value = proto.unpack_key(payload)
            self.virtual.btn(code, value)
        elif typ == proto.SCROLL:
            v, h = proto.unpack_scroll(payload)
            self.virtual.scroll(v, h)
        elif typ == proto.ACQUIRE:
            with self.lock:
                if self.state == "idle":
                    self._change_state("receiving")
        elif typ == proto.RELEASE:
            with self.lock:
                if self.state != "idle":
                    self.pressed_keys.clear()
                    self.pressed_btns.clear()
                    self._change_state("idle")
        elif typ == proto.PING:
            self.send(proto.pong(proto.unpack_u32(payload)))
        elif typ == proto.PONG:
            token = proto.unpack_u32(payload)
            now = int(time.monotonic() * 1000) & 0xFFFFFFFF
            self.rtt_ms = (now - token) & 0xFFFFFFFF
            if self.on_rtt is not None:
                self.on_rtt(self.rtt_ms)
        else:
            self.log(f"ignoring unknown frame type {typ}")

    def _reader_loop(self) -> None:
        while not self.stop.is_set():
            try:
                frame = self.t.recv_frame(timeout=0.2)
            except TransportClosed:
                if not self.stop.is_set():
                    self.log("peer disconnected")
                self.stop.set()
                break
            except proto.ProtocolError as ex:
                self.log(f"protocol error: {ex}")
                self.stop.set()
                break
            if frame is None:
                continue
            try:
                self._dispatch(frame[0], frame[1])
            except (proto.ProtocolError, struct.error) as ex:
                self.log(f"bad frame: {ex}")

    # -- main loop ----------------------------------------------------------
    def run(self) -> None:
        self.reader = threading.Thread(target=self._reader_loop, daemon=True)
        self.reader.start()
        self.log(
            f"ready — local {self.w}x{self.h}, peer {self.peer_name} "
            f"{self.peer_w}x{self.peer_h}, edge {self.edge or 'off'}"
        )
        if self.edge:
            self.log(f"push firmly past the {self.edge} edge, or press Ctrl+Alt+Q")
        else:
            self.log("press Ctrl+Alt+Q to hand control over / take it back")

        devs = [self.local.kbd, self.local.mouse]
        next_ping = time.monotonic() + PING_INTERVAL
        try:
            while not self.stop.is_set():
                try:
                    ready, _, _ = select.select(devs, [], [], FLUSH_INTERVAL)
                except (OSError, ValueError):
                    break

                for dev in ready:
                    try:
                        events = list(dev.read())
                    except OSError:
                        continue
                    if dev is self.local.kbd:
                        for ev in events:
                            if ev.type == e.EV_KEY:
                                self._handle_key(ev.code, ev.value)
                    else:
                        for ev in events:
                            if ev.type == e.EV_REL:
                                if ev.code == e.REL_X:
                                    self.pend_dx += ev.value
                                elif ev.code == e.REL_Y:
                                    self.pend_dy += ev.value
                                elif ev.code == e.REL_WHEEL:
                                    self.pend_v += ev.value
                                elif ev.code == e.REL_HWHEEL:
                                    self.pend_h += ev.value
                            elif ev.type == e.EV_KEY:
                                self._on_btn(ev.code, ev.value)

                now = time.monotonic()
                if now - self.last_flush >= FLUSH_INTERVAL:
                    self.last_flush = now
                    self._flush()
                if now >= next_ping:
                    next_ping = now + PING_INTERVAL
                    self.send(proto.ping(int(now * 1000) & 0xFFFFFFFF))
        finally:
            self.close()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.stop.set()
        with self.lock:
            self._change_state("idle")
        for obj, name in ((self.t, "transport"), (self.local, "local"),
                          (self.virtual, "virtual")):
            try:
                obj.close()
            except Exception:
                pass
