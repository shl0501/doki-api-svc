import pytest
from fastapi import HTTPException

from app.services.common.cursor import decode_cursor, encode_cursor


def test_encode_returns_string():
    result = encode_cursor({"id": 81})
    assert isinstance(result, str)
    assert len(result) > 0


def test_roundtrip():
    payload = {"id": 81}
    assert decode_cursor(encode_cursor(payload)) == payload


def test_roundtrip_compound():
    payload = {"id": 81, "created_at": "2026-06-24T12:00:00Z"}
    assert decode_cursor(encode_cursor(payload)) == payload


def test_decode_invalid_raises_400():
    with pytest.raises(HTTPException) as exc_info:
        decode_cursor("not-valid-base64!!!")
    assert exc_info.value.status_code == 400


def test_decode_valid_base64_but_not_json_raises_400():
    import base64
    bad = base64.urlsafe_b64encode(b"not json").decode()
    with pytest.raises(HTTPException) as exc_info:
        decode_cursor(bad)
    assert exc_info.value.status_code == 400
