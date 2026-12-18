import unittest
from unittest import mock

from btkvm import input_linux as il


class FakeDevice:
    def __init__(self, path):
        self.path = path
        self.closed = False
        self.grabbed = False

    def close(self):
        self.closed = True

    def grab(self):
        self.grabbed = True

    def ungrab(self):
        self.grabbed = False


class TestLocalInput(unittest.TestCase):
    def test_none_paths_are_auto_detected(self):
        opened = []

        def fake_input(path):
            dev = FakeDevice(path)
            opened.append(dev)
            return dev

        with mock.patch.object(
                il, "pick_devices",
                return_value=("/dev/input/event1", "/dev/input/event2")) as pick, \
                mock.patch.object(il, "InputDevice", side_effect=fake_input):
            local = il.LocalInput(None, None)
            pick.assert_called_once_with(None, None)
            self.assertEqual(local.kbd_path, "/dev/input/event1")
            self.assertEqual(local.mouse_path, "/dev/input/event2")
            self.assertEqual([d.path for d in opened],
                             ["/dev/input/event1", "/dev/input/event2"])
            local.close()
            self.assertTrue(all(d.closed for d in opened))

    def test_explicit_paths_skip_auto_detect(self):
        with mock.patch.object(il, "pick_devices") as pick, \
                mock.patch.object(il, "InputDevice",
                                  side_effect=FakeDevice):
            local = il.LocalInput("/dev/input/event7", "/dev/input/event8")
            pick.assert_not_called()
            self.assertEqual(local.kbd_path, "/dev/input/event7")
            self.assertEqual(local.mouse_path, "/dev/input/event8")

    def test_partial_open_is_cleaned_up(self):
        kbd = FakeDevice("/dev/input/event1")

        def fake_input(path):
            if path == "/dev/input/event1":
                return kbd
            raise OSError(13, "Permission denied")

        with mock.patch.object(il, "InputDevice", side_effect=fake_input):
            with self.assertRaises(il.InputSetupError):
                il.LocalInput("/dev/input/event1", "/dev/input/event2")
        self.assertTrue(kbd.closed)

    def test_auto_detect_failure_is_friendly(self):
        with mock.patch.object(
                il, "pick_devices",
                side_effect=il.InputSetupError("could not find a mouse device")):
            with self.assertRaises(il.InputSetupError):
                il.LocalInput(None, None)


if __name__ == "__main__":
    unittest.main()
