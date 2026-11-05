import base64
import json
from typing import Any

from app.errors import BadRequest


class InvalidCursor(BadRequest):
    """목록 cursor 를 읽을 수 없다. 400, 옛 detail 은 문장."""

    code = "INVALID_CURSOR"
    default_message = "cursor가 유효하지 않습니다."


def encode_cursor(payload: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":")).encode()
    ).decode()


def decode_cursor(cursor: str) -> dict[str, Any]:
    try:
        data = base64.urlsafe_b64decode(cursor.encode() + b"==")
        return json.loads(data)
    except Exception:
        raise InvalidCursor()
