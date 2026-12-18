import unittest

from btkvm import proto


class TestProto(unittest.TestCase):
    def test_roundtrip_all_frames_with_partial_feeds(self):
        info = {"magic": proto.MAGIC, "w": 1360, "h": 768, "edge": "right", "name": "test-host"}
        raw = (
            proto.hello(info)
            + proto.acquire()
            + proto.move(-5, 7)
            + proto.key(30, 1)
            + proto.btn(272, 0)
            + proto.scroll(1, -1)
            + proto.release()
            + proto.ping(42)
            + proto.pong(42)
            + proto.welcome(info)
        )
        parser = proto.FrameParser()
        frames = []
        for i in range(0, len(raw), 3):  # deliberately split mid-header/mid-payload
            frames += parser.feed(raw[i:i + 3])

        self.assertEqual([t for t, _ in frames], [
            proto.HELLO, proto.ACQUIRE, proto.MOVE, proto.KEY, proto.BTN,
            proto.SCROLL, proto.RELEASE, proto.PING, proto.PONG, proto.WELCOME,
        ])
        self.assertEqual(proto.unpack_info(frames[0][1]), info)
        self.assertEqual(proto.unpack_move(frames[2][1]), (-5, 7))
        self.assertEqual(proto.unpack_key(frames[3][1]), (30, 1))
        self.assertEqual(proto.unpack_key(frames[4][1]), (272, 0))
        self.assertEqual(proto.unpack_scroll(frames[5][1]), (1, -1))
        self.assertEqual(proto.unpack_u32(frames[7][1]), 42)

    def test_bad_lengths_rejected(self):
        for bad in (b"\x00\x00\x00\x00", b"\xff\xff\xff\xff"):
            with self.assertRaises(proto.ProtocolError):
                proto.FrameParser().feed(bad)

    def test_bad_handshake_rejected(self):
        with self.assertRaises(proto.ProtocolError):
            proto.unpack_info(proto.hello({"magic": "nope", "w": 1, "h": 1})[5:])
        with self.assertRaises(proto.ProtocolError):
            proto.unpack_info(b"not json")

    def test_move_clamped_to_int16_by_sender(self):
        # protocol itself requires int16; struct raises if exceeded
        import struct
        with self.assertRaises(struct.error):
            proto.move(40000, 0)

    def test_data_wrapper_roundtrip_and_validation(self):
        inner = proto.key(30, 1)
        wrapped = proto.data(7, inner)
        frames = proto.FrameParser().feed(wrapped)
        self.assertEqual(len(frames), 1)
        typ, payload = frames[0]
        self.assertEqual(typ, proto.DATA)
        seq, unpacked = proto.unpack_data(payload)
        self.assertEqual(seq, 7)
        self.assertEqual(unpacked, inner)
        with self.assertRaises(proto.ProtocolError):
            proto.data(1, b"")
        with self.assertRaises(proto.ProtocolError):
            proto.data(1, b"not a frame")
        with self.assertRaises(proto.ProtocolError):
            proto.unpack_data(b"short")


if __name__ == "__main__":
    unittest.main()
