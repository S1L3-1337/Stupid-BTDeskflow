"""Wire protocol: length-prefixed frames, 1-byte type + payload.

    +--------+--------+------------------+
    | len:u32| type:u8| payload (len-1)  |
    +--------+--------+------------------+

`len` counts the type byte and the payload (big-endian).
"""
from __future__ import annotations

import json
import struct

MAGIC = "btkvm/1"
MAX_FRAME = 65536

# frame types
HELLO = 1
WELCOME = 2
ACQUIRE = 3
RELEASE = 4
KEY = 5
BTN = 6
MOVE = 7
SCROLL = 8
PING = 9
PONG = 10

_LEN = struct.Struct("!I")
_KEY = struct.Struct("!iB")  # code, value (0 release, 1 press, 2 repeat)
_MOVE = struct.Struct("!hh")  # dx, dy
_SCROLL = struct.Struct("!hh")  # vertical, horizontal
_U32 = struct.Struct("!I")


class ProtocolError(Exception):
    pass


# --------------------------------------------------------------------------- #
# encoders
# --------------------------------------------------------------------------- #
def _frame(typ: int, payload: bytes = b"") -> bytes:
    body = bytes((typ,)) + payload
    return _LEN.pack(len(body)) + body


def hello(info: dict) -> bytes:
    return _frame(HELLO, json.dumps(info).encode())


def welcome(info: dict) -> bytes:
    return _frame(WELCOME, json.dumps(info).encode())


def acquire() -> bytes:
    return _frame(ACQUIRE)


def release() -> bytes:
    return _frame(RELEASE)


def key(code: int, value: int) -> bytes:
    return _frame(KEY, _KEY.pack(code, value))


def btn(code: int, value: int) -> bytes:
    return _frame(BTN, _KEY.pack(code, value))


def move(dx: int, dy: int) -> bytes:
    return _frame(MOVE, _MOVE.pack(dx, dy))


def scroll(vertical: int, horizontal: int) -> bytes:
    return _frame(SCROLL, _SCROLL.pack(vertical, horizontal))


def ping(token: int) -> bytes:
    return _frame(PING, _U32.pack(token & 0xFFFFFFFF))


def pong(token: int) -> bytes:
    return _frame(PONG, _U32.pack(token & 0xFFFFFFFF))


# --------------------------------------------------------------------------- #
# payload decoders
# --------------------------------------------------------------------------- #
def unpack_key(payload: bytes) -> tuple[int, int]:
    return _KEY.unpack(payload)


def unpack_move(payload: bytes) -> tuple[int, int]:
    return _MOVE.unpack(payload)


def unpack_scroll(payload: bytes) -> tuple[int, int]:
    return _SCROLL.unpack(payload)


def unpack_u32(payload: bytes) -> int:
    return _U32.unpack(payload)[0]


def unpack_info(payload: bytes) -> dict:
    try:
        info = json.loads(payload.decode())
    except (UnicodeDecodeError, json.JSONDecodeError) as ex:
        raise ProtocolError(f"bad handshake payload: {ex}") from None
    if not isinstance(info, dict) or info.get("magic") != MAGIC:
        raise ProtocolError("handshake magic/version mismatch")
    if not isinstance(info.get("w"), int) or not isinstance(info.get("h"), int):
        raise ProtocolError("handshake missing screen size")
    return info


# --------------------------------------------------------------------------- #
# stream parser
# --------------------------------------------------------------------------- #
class FrameParser:
    """Incremental parser: feed bytes, get complete (type, payload) frames."""

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, data: bytes) -> list[tuple[int, bytes]]:
        self._buf += data
        out: list[tuple[int, bytes]] = []
        while len(self._buf) >= _LEN.size:
            (n,) = _LEN.unpack_from(self._buf, 0)
            if n < 1 or n > MAX_FRAME:
                raise ProtocolError(f"bad frame length {n}")
            total = _LEN.size + n
            if len(self._buf) < total:
                break
            body = bytes(self._buf[_LEN.size:total])
            del self._buf[:total]
            out.append((body[0], body[1:]))
        return out
