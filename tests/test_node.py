import unittest

from btkvm import proto
from btkvm.node import Node


class FakeTransport:
    def __init__(self):
        self.frames = []
        self.closed = False

    def send_frame(self, frame):
        self.frames.append(frame)

    def recv_frame(self, timeout=None):
        return None

    def close(self):
        self.closed = True

    def types(self):
        out = []
        for typ, _payload in proto.FrameParser().feed(b"".join(self.frames)):
            out.append(typ)
        return out


class FakeInput:
    def __init__(self):
        self.grabbed = False
        self.closed = False

    def set_grabbed(self, value):
        self.grabbed = value

    def close(self):
        self.closed = True


class TestNodeHandover(unittest.TestCase):
    def make_node(self, edge):
        info = {"w": 1000, "h": 500, "name": "local"}
        peer = {"w": 800, "h": 600, "name": "peer"}
        t = FakeTransport()
        node = Node(t, info, peer, FakeInput(), FakeInput(), edge=edge,
                    edge_delay_ms=0, edge_push=0, quiet=True)
        return node, t

    def test_manual_toggle_with_edge_sets_remote_cursor_for_edge_return(self):
        node, t = self.make_node("left")
        node.toggle_control()
        self.assertEqual(node.state, "sending")
        self.assertIsNotNone(node.remote)
        # Moving from the local left edge enters at the peer's right edge.
        self.assertEqual(node.remote.exit_side, "right")
        self.assertEqual(t.types(), [proto.ACQUIRE, proto.MOVE])
        # Moving back out past the peer's right edge releases control.
        node._flush()
        node.state = "sending"
        node.pend_dx = 900
        node.pend_dy = 0
        node.remote.x = node.remote.width - 1
        node._flush()
        self.assertEqual(node.state, "idle")
        self.assertIn(proto.RELEASE, t.types())

    def test_manual_toggle_without_edge_has_no_remote_cursor(self):
        node, t = self.make_node(None)
        node.toggle_control()
        self.assertEqual(node.state, "sending")
        self.assertIsNone(node.remote)
        self.assertEqual(t.types(), [proto.ACQUIRE])

    def test_hotkey_toggle_back_releases(self):
        node, t = self.make_node("right")
        node.toggle_control()
        self.assertEqual(node.state, "sending")
        self.assertEqual(node.remote.exit_side, "left")
        node.toggle_control()
        self.assertEqual(node.state, "idle")
        self.assertIn(proto.RELEASE, t.types())


if __name__ == "__main__":
    unittest.main()
