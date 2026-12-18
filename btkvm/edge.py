"""Pure geometry/state helpers for edge-triggered screen switching."""
from __future__ import annotations

import time

EDGES = ("left", "right", "top", "bottom")
OPPOSITE = {"left": "right", "right": "left", "top": "bottom", "bottom": "top"}

# Switching requires both a deliberate push past the screen edge (in raw
# pointer counts) and a short dwell there. Small accidental nudges near a
# scrollbar, dock or window border are ignored. Set either knob to 0 to
# disable that check; setting both to 0 restores instant switching.
DEFAULT_EDGE_DELAY_MS = 140
DEFAULT_EDGE_PUSH = 60

# Presets exposed in the GUI as "Edge resistance".
EDGE_PRESETS = {
    "light": ("Light touch — quick switching", 80, 30),
    "balanced": ("Balanced — recommended", DEFAULT_EDGE_DELAY_MS,
                 DEFAULT_EDGE_PUSH),
    "firm": ("Firm push — fewest accidents", 240, 110),
    "instant": ("Instant — no resistance", 0, 0),
}


def _clean_delay(delay_ms: int) -> float:
    return max(0, int(delay_ms)) / 1000.0


def _clean_push(push: int) -> float:
    return float(max(0, int(push)))


class _EdgeLogic:
    """Shared over-edge tracking for local and remote cursors."""

    edge: str
    delay: float
    push: float
    _over: bool
    _over_since: float | None
    _over_dist: float

    def _reset_over(self) -> None:
        self._over = False
        self._over_since: float | None = None
        self._over_dist: float = 0.0

    def _arm_or_keep_over(self, now: float) -> None:
        if not self._over:
            self._over = True
            self._over_since = now
        self._over_dist = max(0.0, self._over_amount())

    def _maybe_trigger(self, now: float) -> bool:
        if not self._over:
            return False
        if self.push > 0:
            if self._over_dist < self.push:
                # Pressure is not deliberate yet; the dwell timer starts only
                # once the pointer has been pushed far enough past the edge.
                self._over_since = now
                return False
        if self.delay > 0:
            if self._over_since is None:
                self._over_since = now
            if now - self._over_since < self.delay:
                return False
        self._reset_over()
        return True

    def tick(self, now: float | None = None) -> bool:
        """Check whether a held edge dwell has reached the delay."""
        if not self._over:
            return False
        now = time.monotonic() if now is None else now
        return self._maybe_trigger(now)


class EdgeTracker(_EdgeLogic):
    """Tracks the local pointer (from raw deltas) and reports when it leaves
    the configured edge of the local screen.

    A crossing only fires after the pointer is pushed at least `push` units
    past the edge AND has stayed past it for `delay_ms`. Moving back inside
    cancels a pending crossing. Set one threshold to 0 to disable that check;
    delay_ms=0 and push=0 restores the old immediate crossing.
    """

    def __init__(self, width: int, height: int, edge: str,
                 x: float | None = None, y: float | None = None, *,
                 delay_ms: int = DEFAULT_EDGE_DELAY_MS,
                 push: int = DEFAULT_EDGE_PUSH) -> None:
        if edge not in EDGES:
            raise ValueError(f"bad edge: {edge!r}")
        if width < 2 or height < 2:
            raise ValueError("screen must be at least 2x2")
        self.width = width
        self.height = height
        self.edge = edge
        self.x = width / 2.0 if x is None else float(x)
        self.y = height / 2.0 if y is None else float(y)
        self.delay = _clean_delay(delay_ms)
        self.push = _clean_push(push)
        self._reset_over()

    def fx(self) -> float:
        """Fractional horizontal position, 0..1."""
        return min(max(self.x / (self.width - 1), 0.0), 1.0)

    def fy(self) -> float:
        """Fractional vertical position, 0..1."""
        return min(max(self.y / (self.height - 1), 0.0), 1.0)

    def _crossed(self) -> bool:
        if self.edge == "right":
            return self.x >= self.width
        if self.edge == "left":
            return self.x < 0.0
        if self.edge == "bottom":
            return self.y >= self.height
        return self.y < 0.0

    def _over_amount(self) -> float:
        if self.edge == "right":
            return self.x - (self.width - 1)
        if self.edge == "left":
            return -self.x
        if self.edge == "bottom":
            return self.y - (self.height - 1)
        return -self.y

    def _clamp(self) -> None:
        self.x = min(max(self.x, 0.0), self.width - 1.0)
        self.y = min(max(self.y, 0.0), self.height - 1.0)

    def on_move(self, dx: int, dy: int,
                now: float | None = None) -> bool:
        """Apply a relative move. Return True when a crossing completes."""
        now = time.monotonic() if now is None else now
        self.x += dx
        self.y += dy
        if self._crossed():
            self._arm_or_keep_over(now)
            return self._maybe_trigger(now)
        if self._over:
            self._reset_over()
        self._clamp()
        return False

    def snap_to_edge(self) -> None:
        """Park the tracker at the configured edge (used after handing control
        back, so we do not instantly re-trigger on the next event)."""
        self._reset_over()
        if self.edge == "right":
            self.x = self.width - 1.0
        elif self.edge == "left":
            self.x = 0.0
        elif self.edge == "bottom":
            self.y = self.height - 1.0
        else:
            self.y = 0.0


class RemoteCursor(_EdgeLogic):
    """Tracks the pointer on the peer while we are sending it input.

    `exit_side` is the peer edge where the pointer entered (the opposite of our
    edge). Moving back out past that same edge hands control back; the same
    push + dwell resistance avoids accidental returns while working near the
    edge of the remote screen.
    """

    def __init__(self, width: int, height: int, exit_side: str,
                 x: float, y: float, *,
                 delay_ms: int = DEFAULT_EDGE_DELAY_MS,
                 push: int = DEFAULT_EDGE_PUSH) -> None:
        if exit_side not in EDGES:
            raise ValueError(f"bad exit side: {exit_side!r}")
        self.width = width
        self.height = height
        self.edge = exit_side
        self.exit_side = exit_side
        self.x = float(x)
        self.y = float(y)
        self.delay = _clean_delay(delay_ms)
        self.push = _clean_push(push)
        self._reset_over()

    def _crossed(self) -> bool:
        if self.edge == "left":
            return self.x < 0.0
        if self.edge == "right":
            return self.x >= self.width
        if self.edge == "top":
            return self.y < 0.0
        return self.y >= self.height

    def _over_amount(self) -> float:
        if self.edge == "left":
            return -self.x
        if self.edge == "right":
            return self.x - (self.width - 1)
        if self.edge == "top":
            return -self.y
        return self.y - (self.height - 1)

    def _clamp(self) -> None:
        self.x = min(max(self.x, 0.0), self.width - 1.0)
        self.y = min(max(self.y, 0.0), self.height - 1.0)

    def _clamp_orthogonal(self) -> None:
        if self.edge in ("left", "right"):
            self.y = min(max(self.y, 0.0), self.height - 1.0)
        else:
            self.x = min(max(self.x, 0.0), self.width - 1.0)

    def on_move(self, dx: int, dy: int,
                now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        self.x += dx
        self.y += dy
        if self._crossed():
            self._arm_or_keep_over(now)
            self._clamp_orthogonal()
            return self._maybe_trigger(now)
        if self._over:
            self._reset_over()
        self._clamp()
        return False


def entry_point(sender_edge: str, fx: float, fy: float,
                peer_w: int, peer_h: int) -> tuple[str, int, int]:
    """Where the pointer appears on the peer when leaving `sender_edge`.

    Returns (peer_side_entered, x, y). The peer cursor enters from the edge
    opposite the sender's edge, keeping the position along that edge.
    """
    side = OPPOSITE[sender_edge]
    if side == "left":
        return side, 0, int(fy * (peer_h - 1))
    if side == "right":
        return side, peer_w - 1, int(fy * (peer_h - 1))
    if side == "top":
        return side, int(fx * (peer_w - 1)), 0
    return side, int(fx * (peer_w - 1)), peer_h - 1
