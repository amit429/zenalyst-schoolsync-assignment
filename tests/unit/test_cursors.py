import base64

import pytest

from app.rules.cursors import Cursor, CursorError, decode_cursor, encode_cursor


def test_round_trip_for_rows_and_rejected():
    for cursor in (Cursor(1, 57, "Sunrise Attendance Jun-Nov.csv", 3, 1234),
                   Cursor(2, 9, "gv.xlsx", 418, 77, column="Marks"), Cursor(1, 1, "f", 1, 1, column="")):
        assert decode_cursor(encode_cursor(cursor)) == cursor


def test_cursor_is_opaque_url_safe_text():
    text = encode_cursor(Cursor(1, 57, "a b/c?.csv", 3, 9))
    assert all(ch.isalnum() or ch in "-_" for ch in text)


@pytest.mark.parametrize("text", ["", "!!!", "bm90IGpzb24", base64.urlsafe_b64encode(b"[1,2]").decode(),
                                  base64.urlsafe_b64encode(b'{"v":1}').decode(),
                                  base64.urlsafe_b64encode(b'{"v":"1","b":1,"f":"x","r":1,"i":1}').decode(),
                                  base64.urlsafe_b64encode(b'{"v":true,"b":1,"f":"x","r":1,"i":1}').decode(),
                                  "x" * 5000])
def test_tampered_cursors_are_refused(text):
    with pytest.raises(CursorError):
        decode_cursor(text)
