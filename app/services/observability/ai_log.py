"""AI 판단을 화면에서 볼 수 있게 메모리에 담아 둔다.

`dokilabs.ai` 로 나가는 줄은 stdout 으로 흘러가 버려서, 통화하면서 "지금 왜
저 영상을 골랐지"를 볼 방법이 없었다. 로그 핸들러를 하나 붙여 최근 것만
링 버퍼에 담고, 개발용 페이지가 그걸 읽는다.

**저장하지 않는다.** 재시작하면 사라지는 게 맞다 — 이건 지금 보는 창이지
기록이 아니다. 기록이 필요하면 event_log 를 켠다.
"""

from __future__ import annotations

import logging
import re
from collections import deque
from datetime import datetime
from typing import Any

#: 최근 몇 건까지 들고 있을지. 한 통화가 15턴이라 이 정도면 여러 통화가 담긴다.
CAPACITY = 300

_buffer: deque[dict[str, Any]] = deque(maxlen=CAPACITY)
_seq = 0

_RANKED = re.compile(r"후보순위=([^|]+)")
_JUDGE = re.compile(r"판단:\s*([^|]*)")
_SPEECH = re.compile(r"발화:\s*(.*)$")
_ROLE = re.compile(r"role=(\S+)")


def _parse(message: str) -> dict[str, Any]:
    """로그 한 줄을 화면에 뿌릴 조각으로 쪼갠다."""
    ranked_raw = (_RANKED.search(message) or [None, ""])[1].strip()
    ranked = []
    for part in ranked_raw.split(">"):
        part = part.strip()
        if not part:
            continue
        key, _, score = part.rpartition(":")
        ranked.append({"key": key or part, "score": score if key else ""})
    return {
        "role": (_ROLE.search(message) or [None, ""])[1],
        "ranked": ranked,
        "judgement": (_JUDGE.search(message) or [None, ""])[1].strip(),
        "speech": (_SPEECH.search(message) or [None, ""])[1].strip(),
        "raw": message,
    }


class _Collector(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        global _seq
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001 — 로그 수집이 서비스를 흔들면 안 된다
            return
        _seq += 1
        _buffer.append(
            {
                "seq": _seq,
                "at": datetime.fromtimestamp(record.created).strftime("%H:%M:%S"),
                **_parse(message),
            }
        )


def install() -> None:
    """`dokilabs.ai` 에 수집기를 붙인다. 기존 stdout 출력은 그대로 둔다."""
    logger = logging.getLogger("dokilabs.ai")
    if any(isinstance(h, _Collector) for h in logger.handlers):
        return
    logger.addHandler(_Collector())


def recent(after: int = 0) -> list[dict[str, Any]]:
    """`after` 보다 새 것만. 화면이 폴링으로 이어 받는다."""
    return [row for row in _buffer if row["seq"] > after]
