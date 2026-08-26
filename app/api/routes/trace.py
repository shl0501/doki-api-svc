"""앱이 남기는 흐름 기록.

통화 중 무슨 일이 언제 있었는지를 앱이 서버로 보낸다. 시뮬레이터 로그는 화면을
떠나면 사라지고, 실기기는 아예 볼 수 없다. 클립 다운로드 0.5초 같은 숫자가
여기서 나온다.

받아서 로그로만 남긴다 — 저장하지 않는다. 이건 디버깅 흔적이지 데이터가 아니다.
"""

from fastapi import APIRouter
from pydantic import BaseModel

import logging

router = APIRouter(prefix="/api/v1", tags=["trace"])
trace_log = logging.getLogger("dokilabs.trace")


class TraceRequest(BaseModel):
    step: str
    detail: str | None = None


@router.post("/trace", status_code=204)
async def post_trace(body: TraceRequest) -> None:
    trace_log.info("앱 | %s%s", body.step, f" | {body.detail}" if body.detail else "")
