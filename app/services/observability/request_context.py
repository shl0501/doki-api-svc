"""요청 하나를 서비스 경계 너머까지 따라가게 하는 상관관계 ID.

발급은 엣지(ALB)가 이미 한다 — 모든 요청에 `X-Amzn-Trace-Id` 를 붙인다.
그런데 api-svc → chat-svc 내부 호출은 ALB 를 거치지 않으므로, 그 ID 를
다음 서비스로 실어 나르는 건 호출하는 쪽인 우리만 할 수 있다. 여기가
그 접점이다: 미들웨어가 요청마다 ID 를 정하고, outbound 클라이언트들이
`current_request_id()` 로 꺼내 `X-Request-Id` 헤더에 얹는다.

토큰 형식의 정본은 chat-svc `operations/events.py` 의 `_TOKEN` 이다
(저장소가 달라 import 할 수 없어 여기 복제한다). chat-svc 는 이 규칙에
어긋나는 `X-Request-Id` 를 400 으로 거절하므로, 규칙을 통과하지 못하는
값은 전파 전에 버려야 한다 — 특히 `X-Amzn-Trace-Id` 원문은 `=` 와 `;`
때문에 통과하지 못하고, `Root=` 뒤의 값만 통과한다.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from contextvars import ContextVar

REQUEST_ID_HEADER = "X-Request-Id"

# chat-svc src/relationship_quest_chat/operations/events.py 의 _TOKEN 과 같은 규칙.
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")

_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)


def is_valid_request_id(value: object) -> bool:
    return isinstance(value, str) and _TOKEN.fullmatch(value) is not None


def resolve_request_id(headers: Mapping[str, str]) -> str:
    """이 요청의 ID 를 정한다. 무효한 값은 400 대신 조용히 버린다 —
    공개면에서 남의 헤더 실수로 요청을 깨는 건 우리 손해다."""
    supplied = (headers.get(REQUEST_ID_HEADER) or "").strip()
    if is_valid_request_id(supplied):
        return supplied
    # ALB 가 붙인 X-Amzn-Trace-Id ("Root=1-...;Parent=...;...") 에서 Root 값만.
    trace = headers.get("X-Amzn-Trace-Id") or ""
    for segment in trace.split(";"):
        key, _, value = segment.strip().partition("=")
        if key == "Root" and is_valid_request_id(value):
            return value
    return str(uuid.uuid4())


def bind_request_id(request_id: str):
    """미들웨어 전용. call_next 앞에서 불러야 라우트 핸들러와 거기서 만든
    배경 태스크까지 contextvar 를 상속받는다. 반환된 토큰으로 reset 한다."""
    return _request_id.set(request_id)


def unbind_request_id(token) -> None:
    _request_id.reset(token)


def current_request_id() -> str | None:
    """요청 컨텍스트 밖(기동 복구 등)에서는 None — 호출부는 헤더를 생략하고,
    chat-svc 가 자기 ID 를 새로 만든다."""
    return _request_id.get()


JOB_REQUEST_ID_PREFIX = "job-"


def outbound_request_id(*, job_fallback: bool = False) -> str | None:
    """chat-svc 호출에 실을 `X-Request-Id`.

    요청 문맥이 있으면 그 ID 다. 없으면(배경 정산·복구 워커) `job_fallback` 일 때
    `job-<uuid>` 를 새로 만든다 — chat-svc 로그에서 사용자 요청과 배경 작업을 접두사로
    가를 수 있다. 호출 하나마다 새로 만든다. 워커 루프의 문맥에 묶으면 그 뒤의 모든
    작업이 같은 ID 를 나눠 쓰게 되기 때문이다. 꺼져 있으면 예전처럼 None(헤더 생략)이다.
    """
    request_id = _request_id.get()
    if request_id is not None:
        return request_id
    if job_fallback:
        return f"{JOB_REQUEST_ID_PREFIX}{uuid.uuid4()}"
    return None

