import threading
import unittest
from unittest import mock

from btkvm import session


class FakeTransport:
    def __init__(self):
        self.closed = False
        self.sent = []

    def recv_frame(self, timeout=None):
        # Simulate waiting without a peer for a while.
        return None

    def send_frame(self, frame):
        self.sent.append(frame)


class TestHandshake(unittest.TestCase):
    def test_cancel_interrupts_waiting_server_handshake(self):
        cancel = threading.Event()
        t = FakeTransport()

        def later():
            cancel.set()

        threading.Timer(0.05, later).start()
        with self.assertRaises(ConnectionAbortedError):
            session.handshake(t, {"w": 1, "h": 1}, True, cancel=cancel)
        self.assertEqual(t.sent, [])

    def test_cancel_interrupts_waiting_client_handshake(self):
        cancel = threading.Event()
        cancel.set()
        t = FakeTransport()
        with self.assertRaises(ConnectionAbortedError):
            session.handshake(t, {"w": 1, "h": 1}, False, cancel=cancel)
        self.assertEqual(t.sent, [])

    def test_make_info_uses_hostname(self):
        with mock.patch.object(session.socket, "gethostname", return_value="host-1"):
            info = session.make_info((800, 600), "left")
        self.assertEqual(info["name"], "host-1")
        self.assertEqual((info["w"], info["h"], info["edge"]), (800, 600, "left"))
        self.assertEqual(info["magic"], session.proto.MAGIC)


if __name__ == "__main__":
    unittest.main()
