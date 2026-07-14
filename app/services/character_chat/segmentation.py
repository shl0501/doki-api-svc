"""응답 문단 분절 — batch/스트리밍 공용 규칙 (스펙 §12 D12).

연속 개행 2개 이상에서 분리, 세그먼트 strip, 빈 세그먼트 제거.
스트리밍 전환 시 동일 규칙을 증분 적용한다 (\\n\\n 경계에서 flush — D15).
"""

import re

_PARAGRAPH_BREAK = re.compile(r"\n{2,}")


def split_reply(text: str) -> list[str]:
    segments = [segment.strip() for segment in _PARAGRAPH_BREAK.split(text)]
    segments = [segment for segment in segments if segment]
    return segments or [text.strip()]
