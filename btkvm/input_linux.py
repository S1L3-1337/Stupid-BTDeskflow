"""Linux evdev capture + uinput injection."""
from __future__ import annotations

import glob
import sys

import evdev
from evdev import InputDevice, UInput, ecodes as e

VIRTUAL_PREFIX = "btkvm"
EVENT_GLOB = "/dev/input/event*"


class InputSetupError(Exception):
    pass


def _caps(dev: InputDevice) -> tuple[set[int], set[int]]:
    caps = dev.capabilities(absinfo=False)
    return set(caps.get(e.EV_KEY, [])), set(caps.get(e.EV_REL, []))


def _is_keyboard(keys: set[int], rels: set[int]) -> bool:
    return {e.KEY_A, e.KEY_Z, e.KEY_SPACE} <= keys


def _is_mouse(keys: set[int], rels: set[int]) -> bool:
    return {e.REL_X, e.REL_Y, e.BTN_LEFT} <= (rels | keys) and {e.REL_X, e.REL_Y} <= rels and e.BTN_LEFT in keys


def _event_paths() -> list[str]:
    # NOTE: evdev.list_devices() filters out devices we cannot read, which
    # hides exactly the permission problem we want `btkvm list` to show.
    return sorted(glob.glob(EVENT_GLOB), key=_path_key)


def list_devices():
    """Yield (path, name, kind) for real input devices, skipping our virtual ones."""
    for path in _event_paths():
        try:
            dev = InputDevice(path)
        except OSError as ex:
            yield path, f"<unreadable: {ex.strerror}>", "unreadable"
            continue
        try:
            if dev.name.startswith(VIRTUAL_PREFIX):
                continue
            keys, rels = _caps(dev)
            if _is_keyboard(keys, rels):
                kind = "keyboard"
            elif _is_mouse(keys, rels):
                kind = "mouse"
            else:
                kind = "other"
            yield path, dev.name, kind
        finally:
            dev.close()


def _path_key(path: str):
    tail = "".join(ch for ch in path if ch.isdigit())
    return (path.rstrip("0123456789"), int(tail) if tail else 0)


def pick_devices(keyboard: str | None = None, mouse: str | None = None) -> tuple[str, str]:
    """Return (keyboard_path, mouse_path). Explicit paths win; otherwise pick
    the first keyboard-ish and mouse-ish device."""
    kbd = mouse_p = None
    found_kbd: list[str] = []
    found_mouse: list[str] = []
    for path in _event_paths():
        try:
            dev = InputDevice(path)
        except OSError:
            continue
        try:
            if dev.name.startswith(VIRTUAL_PREFIX):
                continue
            keys, rels = _caps(dev)
            if _is_keyboard(keys, rels):
                found_kbd.append(path)
            elif _is_mouse(keys, rels):
                found_mouse.append(path)
        finally:
            dev.close()

    if keyboard:
        kbd = keyboard
    elif found_kbd:
        kbd = found_kbd[0]

    if mouse:
        mouse_p = mouse
    elif found_mouse:
        # prefer a dedicated pointer over a keyboard/touchpad combo
        mouse_p = found_mouse[0]

    if not kbd or not mouse_p:
        missing = []
        if not kbd:
            missing.append("keyboard")
        if not mouse_p:
            missing.append("mouse")
        raise InputSetupError(
            "could not find a %s device. Run `python3 -m btkvm list` to see "
            "devices, then pass --keyboard / --mouse PATH. If the list is empty "
            "or unreadable, you need read access to /dev/input/event* "
            "(see README: udev rule)." % " and ".join(missing)
        )
    return kbd, mouse_p


def _all_codes(group) -> list[int]:
    """All integer codes in an ecodes table.

    python-evdev versions differ in orientation: some map name -> code, 1.9+
    maps code -> name. Accept either.
    """
    seen = set()
    for key, value in group.items():
        if isinstance(key, int):
            seen.add(key)
        if isinstance(value, int):
            seen.add(value)
    return sorted(seen)


class LocalInput:
    """Physical keyboard + mouse. Grab them to keep local input out of the way."""

    def __init__(self, kbd_path: str | None = None,
                 mouse_path: str | None = None) -> None:
        if kbd_path is None or mouse_path is None:
            auto_kbd, auto_mouse = pick_devices(kbd_path, mouse_path)
            kbd_path = kbd_path or auto_kbd
            mouse_path = mouse_path or auto_mouse
        self.kbd = None
        self.mouse = None
        try:
            self.kbd = InputDevice(kbd_path)
            self.mouse = InputDevice(mouse_path)
        except (OSError, TypeError) as ex:
            for dev in (self.kbd, self.mouse):
                if dev is not None:
                    try:
                        dev.close()
                    except Exception:
                        pass
            raise InputSetupError(
                f"cannot open input device {kbd_path!r} / {mouse_path!r}: {ex}"
            ) from None
        self.kbd_path = kbd_path
        self.mouse_path = mouse_path
        self._grabbed = False

    def set_grabbed(self, grab: bool) -> None:
        if grab == self._grabbed:
            return
        devs = (self.kbd,) if self.kbd.path == self.mouse.path else (self.kbd, self.mouse)
        for dev in devs:
            try:
                if grab:
                    dev.grab()
                else:
                    dev.ungrab()
            except OSError as ex:
                print(f"btkvm: {'grab' if grab else 'ungrab'} {dev.path} failed: {ex}",
                      file=sys.stderr)
        self._grabbed = grab

    def close(self) -> None:
        try:
            self.set_grabbed(False)
        except Exception:
            pass
        for dev in (self.kbd, self.mouse):
            try:
                dev.close()
            except Exception:
                pass


class VirtualInput:
    """uinput devices the peer's events are injected into."""

    def __init__(self) -> None:
        key_codes = [c for c in _all_codes(e.KEY) if 0 < c < e.KEY_MAX]
        # Only mouse buttons here. Advertising BTN_JOYSTICK/BTN_GAMEPAD makes
        # udev's input_id tag the device as a joystick (ID_INPUT_JOYSTICK=1),
        # and libinput/KWin then ignore it as a pointer.
        btn_codes = [c for c in range(e.BTN_MOUSE, e.BTN_TASK + 1)]
        self.kbd = UInput(
            {e.EV_KEY: key_codes},
            name="btkvm virtual keyboard",
            bustype=e.BUS_USB,
            vendor=0xB7C0,
            product=0x0001,
            version=1,
        )
        try:
            self.mouse = UInput(
                {
                    e.EV_KEY: btn_codes,
                    e.EV_REL: [e.REL_X, e.REL_Y, e.REL_WHEEL, e.REL_HWHEEL],
                },
                name="btkvm virtual mouse",
                bustype=e.BUS_USB,
                vendor=0xB7C0,
                product=0x0002,
                version=1,
            )
        except Exception:
            try:
                self.kbd.close()
            except Exception:
                pass
            raise

    def key(self, code: int, value: int) -> None:
        self.kbd.write(e.EV_KEY, code, value)
        self.kbd.syn()

    def btn(self, code: int, value: int) -> None:
        self.mouse.write(e.EV_KEY, code, value)
        self.mouse.syn()

    def move(self, dx: int, dy: int) -> None:
        if dx:
            self.mouse.write(e.EV_REL, e.REL_X, dx)
        if dy:
            self.mouse.write(e.EV_REL, e.REL_Y, dy)
        self.mouse.syn()

    def scroll(self, vertical: int, horizontal: int) -> None:
        if vertical:
            self.mouse.write(e.EV_REL, e.REL_WHEEL, vertical)
        if horizontal:
            self.mouse.write(e.EV_REL, e.REL_HWHEEL, horizontal)
        self.mouse.syn()

    def close(self) -> None:
        for dev in (self.kbd, self.mouse):
            try:
                dev.close()
            except Exception:
                pass
