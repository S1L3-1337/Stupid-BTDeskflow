"""Wire protocol: length-prefixed frames, 1-byte type + payload.

    +--------+--------+------------------+
    | len:u32| type:u8| payload (len-1)  |
    +--------+--------+------------------+

`len` counts the type byte and the payload (big-endian).
"""
from __future__ import annotations

import json
import struct

MAGIC = "btkvm/2"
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
DATA = 11  # redundant-link wrapper: u64 sequence + complete inner frame

_LEN = struct.Struct("!I")
_KEY = struct.Struct("!iB")  # code, value (0 release, 1 press, 2 repeat)
_MOVE = struct.Struct("!hh")  # dx, dy
_SCROLL = struct.Struct("!hh")  # vertical, horizontal
_U32 = struct.Struct("!I")
_U64 = struct.Struct("!Q")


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


def data(seq: int, frame: bytes) -> bytes:
    """Wrap one complete framed message for the redundant-link transport."""
    if len(frame) < _LEN.size + 1:
        raise ProtocolError("cannot wrap an empty frame")
    if len(frame) > MAX_FRAME - 1 - _U64.size:
        raise ProtocolError("inner frame too large for redundant link")
    (n,) = _LEN.unpack_from(frame, 0)
    if n < 1 or len(frame) != _LEN.size + n:
        raise ProtocolError("inner value is not exactly one frame")
    return _frame(DATA, _U64.pack(seq & 0xFFFFFFFFFFFFFFFF) + frame)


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


def unpack_data(payload: bytes) -> tuple[int, bytes]:
    if len(payload) < _U64.size + _LEN.size + 1:
        raise ProtocolError("short DATA payload")
    seq, = _U64.unpack_from(payload, 0)
    inner = payload[_U64.size:]
    (n,) = _LEN.unpack_from(inner, 0)
    if n < 1 or len(inner) != _LEN.size + n:
        raise ProtocolError("DATA payload does not contain exactly one frame")
    return seq, inner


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
