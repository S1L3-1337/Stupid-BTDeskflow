import unittest

from btkvm.edge import (
    DEFAULT_EDGE_DELAY_MS,
    DEFAULT_EDGE_PUSH,
    EDGE_PRESETS,
    EdgeTracker,
    RemoteCursor,
    entry_point,
)


class TestEdgeTracker(unittest.TestCase):
    def test_right_edge_crossing(self):
        t = EdgeTracker(100, 50, "right", x=97, y=10, delay_ms=0, push=0)
        self.assertFalse(t.on_move(1, 0))  # x=98
        self.assertFalse(t.on_move(1, 0))  # x=99 (at edge, not over)
        self.assertTrue(t.on_move(1, 0))   # x=100 -> leaves

    def test_left_edge_crossing(self):
        t = EdgeTracker(100, 50, "left", x=1, y=10, delay_ms=0, push=0)
        self.assertFalse(t.on_move(-1, 0))  # x=0
        self.assertTrue(t.on_move(-1, 0))   # x=-1

    def test_bottom_edge_crossing(self):
        t = EdgeTracker(100, 50, "bottom", x=10, y=48, delay_ms=0, push=0)
        self.assertFalse(t.on_move(0, 1))  # y=49
        self.assertTrue(t.on_move(0, 1))   # y=50

    def test_top_edge_crossing(self):
        t = EdgeTracker(100, 50, "top", x=10, y=1, delay_ms=0, push=0)
        self.assertFalse(t.on_move(0, -1))  # y=0
        self.assertTrue(t.on_move(0, -1))   # y=-1

    def test_clamps_orthogonal_axis(self):
        t = EdgeTracker(100, 50, "right", x=50, y=49)
        self.assertFalse(t.on_move(0, 100))
        self.assertAlmostEqual(t.y, 49.0)
        self.assertAlmostEqual(t.x, 50.0)

    def test_snap_prevents_immediate_retrigger_on_vertical(self):
        t = EdgeTracker(100, 50, "right", x=99, y=10, delay_ms=0, push=0)
        t.snap_to_edge()
        self.assertFalse(t.on_move(0, 5))
        self.assertTrue(t.on_move(1, 0))

    def test_fractions(self):
        t = EdgeTracker(101, 51, "right", x=50, y=25)
        self.assertAlmostEqual(t.fx(), 0.5)
        self.assertAlmostEqual(t.fy(), 0.5)

    def test_defaults_require_push_and_dwell(self):
        t = EdgeTracker(100, 50, "right", x=99, y=10)
        self.assertEqual((t.delay, t.push),
                         (DEFAULT_EDGE_DELAY_MS / 1000.0,
                          float(DEFAULT_EDGE_PUSH)))
        # A small overshoot does not trigger even after waiting a long time.
        self.assertFalse(t.on_move(5, 0, now=10.0))
        self.assertFalse(t.tick(now=20.0))
        # Enough push, but not yet enough dwell time.
        self.assertFalse(t.on_move(70, 0, now=20.0))
        self.assertFalse(t.tick(now=20.1))
        self.assertTrue(t.tick(now=20.2))

    def test_pressure_builds_with_continued_push(self):
        t = EdgeTracker(100, 50, "right", x=99, y=10,
                        delay_ms=0, push=60)
        self.assertFalse(t.on_move(20, 0, now=0.0))
        self.assertFalse(t.on_move(20, 0, now=0.01))
        self.assertFalse(t.on_move(19, 0, now=0.02))
        self.assertTrue(t.on_move(1, 0, now=0.03))

    def test_backing_off_reduces_pressure(self):
        t = EdgeTracker(100, 50, "right", x=99, y=10,
                        delay_ms=100, push=60)
        self.assertFalse(t.on_move(70, 0, now=0.0))   # 70 past, waiting
        self.assertFalse(t.on_move(-30, 0, now=0.05))  # back to 40 past
        self.assertFalse(t.tick(now=1.0))               # pressure too low
        self.assertFalse(t.on_move(30, 0, now=1.05))   # 70 past again
        self.assertTrue(t.tick(now=1.15))

    def test_moving_back_inside_cancels_pending_crossing(self):
        t = EdgeTracker(100, 50, "right", x=99, y=10,
                        delay_ms=100, push=60)
        self.assertFalse(t.on_move(70, 0, now=0.0))
        self.assertFalse(t.on_move(-71, 0, now=0.05))  # x=98, back inside
        self.assertFalse(t.tick(now=2.0))

    def test_presets_are_valid_and_balanced_matches_defaults(self):
        self.assertIn("balanced", EDGE_PRESETS)
        for key, (_label, delay, push) in EDGE_PRESETS.items():
            with self.subTest(key):
                self.assertGreaterEqual(delay, 0)
                self.assertGreaterEqual(push, 0)
                t = EdgeTracker(100, 50, "right", x=99, y=10,
                                delay_ms=delay, push=push)
                self.assertEqual(t.delay, delay / 1000.0)
                self.assertEqual(t.push, float(push))
        if EDGE_PRESETS["balanced"][1:] != (DEFAULT_EDGE_DELAY_MS,
                                            DEFAULT_EDGE_PUSH):
            self.fail("balanced preset must match defaults")

    def test_zero_delay_uses_push_only(self):
        t = EdgeTracker(100, 50, "right", x=99, y=10, delay_ms=0, push=60)
        self.assertFalse(t.on_move(30, 0))
        self.assertTrue(t.on_move(30, 0))

    def test_zero_push_uses_dwell_only(self):
        t = EdgeTracker(100, 50, "right", x=99, y=10,
                        delay_ms=100, push=0)
        self.assertFalse(t.on_move(1, 0, now=0.0))
        self.assertFalse(t.tick(now=0.05))
        self.assertTrue(t.tick(now=0.1))


class TestRemoteCursor(unittest.TestCase):
    def test_exit_back_where_it_entered(self):
        # sender leaves right edge -> peer cursor enters at peer's left edge
        side, x, y = entry_point("right", 0.5, 0.25, 200, 100)
        self.assertEqual((side, x, y), ("left", 0, 24))

        rc = RemoteCursor(200, 100, side, x, y, delay_ms=0, push=0)
        self.assertEqual(rc.exit_side, "left")
        self.assertFalse(rc.on_move(10, 5))   # moving into peer
        self.assertFalse(rc.on_move(-10, 0))  # back to x=0
        self.assertTrue(rc.on_move(-1, 0))    # past the left edge -> release

    def test_exit_for_each_side(self):
        cases = [
            ("left", RemoteCursor(100, 50, "left", 0, 10, delay_ms=0, push=0),
             (-1, 0)),
            ("right", RemoteCursor(100, 50, "right", 99, 10, delay_ms=0, push=0),
             (1, 0)),
            ("top", RemoteCursor(100, 50, "top", 10, 0, delay_ms=0, push=0),
             (0, -1)),
            ("bottom", RemoteCursor(100, 50, "bottom", 10, 49, delay_ms=0, push=0),
             (0, 1)),
        ]
        for name, rc, (dx, dy) in cases:
            with self.subTest(name):
                self.assertEqual(rc.exit_side, name)
                self.assertTrue(rc.on_move(dx, dy))

    def test_remote_resistance_requires_push_and_dwell(self):
        rc = RemoteCursor(100, 50, "left", 0, 10)
        self.assertFalse(rc.on_move(-30, 0, now=1.0))
        self.assertFalse(rc.on_move(-30, 0, now=1.01))
        self.assertFalse(rc.tick(now=1.1))
        self.assertTrue(rc.tick(now=1.15))

    def test_entry_points(self):
        self.assertEqual(entry_point("left", 0.5, 0.5, 100, 50),
                         ("right", 99, 24))
        self.assertEqual(entry_point("bottom", 0.5, 0.5, 100, 50),
                         ("top", 49, 0))
        self.assertEqual(entry_point("top", 0.5, 0.5, 100, 50),
                         ("bottom", 49, 49))


if __name__ == "__main__":
    unittest.main()
