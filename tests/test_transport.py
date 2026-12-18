import socket
import time
import unittest

from btkvm import proto
from btkvm import transport


def _wait_until(predicate, timeout=2.0, interval=0.01):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


class TestRedundantTransport(unittest.TestCase):
    def setUp(self):
        self._cleanups = []

    def tearDown(self):
        while self._cleanups:
            cleanup = self._cleanups.pop()
            try:
                cleanup()
            except Exception:
                pass

    def _track(self, closeable):
        self._cleanups.append(closeable.close)
        return closeable

    def _track_socket(self, sock):
        self._cleanups.append(sock.close)
        return sock

    def _make_pair(self, labels=("BT", "Wi-Fi")):
        """Create two RedundantTransport peers joined by socketpair paths."""
        a_transports = []
        b_transports = []
        a_paths = []
        b_paths = []
        for label in labels:
            sock_a, sock_b = socket.socketpair()
            self._track_socket(sock_a)
            self._track_socket(sock_b)
            t_a = self._track(transport.Transport(sock_a))
            t_b = self._track(transport.Transport(sock_b))
            a_transports.append(t_a)
            b_transports.append(t_b)
            a_paths.append((label, t_a))
            b_paths.append((label, t_b))
        side_a = self._track(transport.RedundantTransport(a_paths))
        side_b = self._track(transport.RedundantTransport(b_paths))
        return side_a, side_b, a_transports, b_transports

    def test_single_frame_delivered_once_across_two_paths(self):
        a, b, _, _ = self._make_pair()
        expected = proto.key(30, 1)

        a.send_frame(expected)

        frame = b.recv_frame(timeout=2.0)
        self.assertIsNotNone(frame)
        self.assertEqual(frame, proto.FrameParser().feed(expected)[0])
        # The copy on the slower second path must be suppressed.
        self.assertIsNone(b.recv_frame(timeout=0.3))

    def test_sequence_delivered_in_order_exactly_once(self):
        a, b, _, _ = self._make_pair()
        frames = [
            proto.acquire(),
            proto.move(-5, 7),
            proto.key(30, 1),
            proto.key(30, 0),
            proto.release(),
        ]
        expected = [
            proto.FrameParser().feed(frame)[0] for frame in frames
        ]

        for frame in frames:
            a.send_frame(frame)

        received = [b.recv_frame(timeout=2.0) for _ in frames]
        self.assertEqual(received, expected)
        # No path may deliver a duplicate after the sequence completes.
        self.assertIsNone(b.recv_frame(timeout=0.3))

    def test_remaining_path_works_after_one_path_closed(self):
        a, b, a_transports, b_transports = self._make_pair()

        # Physically close the first path on both ends.
        b_transports[0].close()
        a_transports[0].close()

        self.assertTrue(_wait_until(
            lambda: a.live_labels() == ["Wi-Fi"]
            and b.live_labels() == ["Wi-Fi"]
        ), (a.live_labels(), b.live_labels()))

        frame_ab = proto.move(12, -8)
        a.send_frame(frame_ab)
        self.assertEqual(
            b.recv_frame(timeout=2.0),
            proto.FrameParser().feed(frame_ab)[0],
        )

        frame_ba = proto.btn(272, 1)
        b.send_frame(frame_ba)
        self.assertEqual(
            a.recv_frame(timeout=2.0),
            proto.FrameParser().feed(frame_ba)[0],
        )

        self.assertIsNone(a.recv_frame(timeout=0.2))
        self.assertIsNone(b.recv_frame(timeout=0.2))

    def test_all_paths_closed_raises_transport_closed(self):
        a, b, a_transports, b_transports = self._make_pair()

        for t in b_transports:
            t.close()
        for t in a_transports:
            t.close()

        self.assertTrue(_wait_until(
            lambda: a.live_labels() == [] and b.live_labels() == []
        ), (a.live_labels(), b.live_labels()))

        with self.assertRaises(transport.TransportClosed):
            a.recv_frame(timeout=2.0)
        with self.assertRaises(transport.TransportClosed):
            b.recv_frame(timeout=2.0)

    def test_close_raises_transport_closed(self):
        a, _, _, _ = self._make_pair()
        a.close()
        with self.assertRaises(transport.TransportClosed):
            a.recv_frame(timeout=0.5)
        with self.assertRaises(transport.TransportClosed):
            a.send_frame(proto.ping(1))

    def test_stale_and_duplicate_sequence_frames_dropped(self):
        # Raw peer injects manually wrapped frames into one RedundantTransport.
        sock_raw, sock_redundant = socket.socketpair()
        self._track_socket(sock_raw)
        self._track_socket(sock_redundant)
        raw = self._track(transport.Transport(sock_raw))
        remote = self._track(transport.Transport(sock_redundant))
        receiver = self._track(transport.RedundantTransport(
            [("BT", remote)]))

        f5 = proto.key(30, 1)
        f3 = proto.move(1, 2)   # stale/out of order
        f5_dup = proto.key(30, 1)  # duplicate sequence
        f6 = proto.key(31, 0)

        raw.send_frame(proto.data(5, f5))
        raw.send_frame(proto.data(3, f3))
        raw.send_frame(proto.data(5, f5_dup))
        raw.send_frame(proto.data(6, f6))

        self.assertEqual(
            receiver.recv_frame(timeout=2.0),
            proto.FrameParser().feed(f5)[0],
        )
        self.assertEqual(
            receiver.recv_frame(timeout=2.0),
            proto.FrameParser().feed(f6)[0],
        )
        self.assertIsNone(receiver.recv_frame(timeout=0.3))


if __name__ == "__main__":
    unittest.main()
