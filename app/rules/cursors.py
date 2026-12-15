"""Opaque paging cursors (architecture decision D7).

A cursor is URL-safe base64 of a small JSON object: which version and build the listing reads, and the
key of the last row returned. Clients must treat it as opaque. It is untrusted input: decode_cursor
checks its shape here, and the read service checks that the build belongs to the caller's dataset.
"""
from __future__ import annotations

import base64
import binascii
import json
from dataclasses import dataclass

MAX_CURSOR_LENGTH = 2048


class CursorError(ValueError):
    """The cursor is not one this service issued."""


@dataclass(frozen=True)
class Cursor:
    version: int
    build_no: int
    source_file: str
    source_row: int
    raw_id: int
    column: str | None = None   # /rejected only: the column of the last value returned ('' for duplicate_id)


def encode_cursor(cursor: Cursor) -> str:
    payload = {"v": cursor.version, "b": cursor.build_no, "f": cursor.source_file, "r": cursor.source_row,
               "i": cursor.raw_id}
    if cursor.column is not None:
        payload["c"] = cursor.column
    text = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()
    return base64.urlsafe_b64encode(text).decode().rstrip("=")


def decode_cursor(text: str) -> Cursor:
    if not text or len(text) > MAX_CURSOR_LENGTH:
        raise CursorError("cursor is empty or too long")
    try:
        payload = json.loads(base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)))
    except (binascii.Error, ValueError) as exc:
        raise CursorError("cursor is not valid") from exc
    if not isinstance(payload, dict):
        raise CursorError("cursor is not valid")
    ints = {key: payload.get(key) for key in ("v", "b", "r", "i")}
    # bool is a subclass of int in Python: refuse it explicitly.
    if any(not isinstance(v, int) or isinstance(v, bool) for v in ints.values()):
        raise CursorError("cursor is not valid")
    if not isinstance(payload.get("f"), str) or not isinstance(payload.get("c", ""), str):
        raise CursorError("cursor is not valid")
    return Cursor(ints["v"], ints["b"], payload["f"], ints["r"], ints["i"], payload.get("c"))
