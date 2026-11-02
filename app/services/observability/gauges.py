"""동시 접속·통화 지표를 일정 간격(기본 1분)으로 CloudWatch EMF 로그로 남긴다.

EMF 는 로그 한 줄 전체가 `_aws` 를 최상위에 둔 JSON 이어야 지표로 뽑힌다. 운영 로그
포맷터(`logging_config.OperationalFormatter`)는 메시지를 `message` 필드 안에 넣으므로,
이 줄만은 전용 로거(`dokilabs.metrics`)가 포맷터 없이 그대로 stdout 에 쓴다.

지표(네임스페이스 `Influencer/<APP_ENV>/api`, 차원 없음, 단위 Count):

- `OpenChatStreams`: 이 프로세스의 `StreamCapacity` 가 지금 쥐고 있는 대화 스트림 수.
  프로세스마다 따로 세므로 CloudWatch 에서 Sum 으로 합쳐 본다. 스트림을 받는
  프로세스(`api_process_role` 이 http·combined)만 남긴다.
- `ActiveCalls`: `video_chatting.status='active'` 행 수. 종료 신호를 못 받은 통화를
  정리하는 작업(LLD-B 7장) 전에는 실제보다 크다.
- `ActiveMembers5m`: 최근 5분 `event_log` 에 회원 ID 가 찍힌 서로 다른 회원 수. 지금
  회원 ID 를 싣는 기록은 통화 시작·나가기·클립 선택뿐이라, 글 채팅만 한 회원은 빠진다
  (하한이다). `EVENT_LOG_ENABLED=false` 면 남기지 않는다.

DB 지표 둘은 전체 값이라 프로세스 하나만 남기면 된다. 배경 작업을 도는 프로세스
(`api_process_role` 이 control·combined)만 남기고, combined 가 여러 개면 같은 값이 여러 번
나가므로 Maximum 으로 본다.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import distinct, func, select

from app.services.common.db_work_budget import adopt_role, db_work_session

logger = logging.getLogger(__name__)
metrics_logger = logging.getLogger("dokilabs.metrics")

ACTIVE_MEMBER_WINDOW = timedelta(minutes=5)
#: DB 조회 한 번의 상한. 넘기면 그 회차는 건너뛴다.
DB_TIMEOUT_SECONDS = 10.0


def namespace(app_env: str) -> str:
    return f"Influencer/{app_env}/api"


def emf_line(ns: str, values: dict[str, int], *, timestamp_ms: int) -> str:
    """EMF 한 줄. 값이 없으면 지표 정의도 없다."""
    return json.dumps(
        {
            "_aws": {
                "Timestamp": timestamp_ms,
                "CloudWatchMetrics": [
                    {
                        "Namespace": ns,
                        "Dimensions": [[]],
                        "Metrics": [{"Name": name, "Unit": "Count"} for name in values],
                    }
                ],
            },
            **values,
        },
        separators=(",", ":"),
        sort_keys=True,
    )


class _RawFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return record.getMessage()


def _install_raw_handler() -> None:
    """`configure_logging` 이 루트 핸들러를 갈아 끼워도 이 로거의 줄은 JSON 그대로 나간다."""
    if any(getattr(h, "_dokilabs_emf", False) for h in metrics_logger.handlers):
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(_RawFormatter())
    handler._dokilabs_emf = True  # type: ignore[attr-defined]
    metrics_logger.addHandler(handler)
    metrics_logger.setLevel(logging.INFO)
    metrics_logger.propagate = False


async def db_gauges(session_factory, *, now: datetime, include_members: bool) -> dict[str, int]:
    from app.models.chatting.video_chatting import VideoChatting, VideoChattingStatus
    from app.models.observability.event_log import EventLog

    values: dict[str, int] = {}
    async with db_work_session("background", session_factory=session_factory) as db:
        values["ActiveCalls"] = int(
            await db.scalar(
                select(func.count())
                .select_from(VideoChatting)
                .where(VideoChatting.status == VideoChattingStatus.ACTIVE.value)
            )
            or 0
        )
        if include_members:
            values["ActiveMembers5m"] = int(
                await db.scalar(
                    select(func.count(distinct(EventLog.member_id))).where(
                        EventLog.at >= now - ACTIVE_MEMBER_WINDOW,
                        EventLog.member_id.is_not(None),
                    )
                )
                or 0
            )
    return values


class GaugeEmitter:
    """프로세스 하나에 하나. lifespan 이 세우고 내린다."""

    def __init__(
        self,
        *,
        app_state: Any,
        session_factory,
        app_env: str,
        interval_seconds: float,
        stream_gauges: bool,
        db_gauges: bool,
        include_members: bool,
    ) -> None:
        self._state = app_state
        self._session_factory = session_factory
        self._namespace = namespace(app_env)
        self._interval = interval_seconds
        self._stream_gauges = stream_gauges
        self._db_gauges = db_gauges
        self._include_members = include_members
        self._task: asyncio.Task | None = None

    async def collect(self, *, now: datetime | None = None) -> dict[str, int]:
        values: dict[str, int] = {}
        if self._stream_gauges:
            capacity = getattr(self._state, "chat_stream_capacity", None)
            if capacity is not None:
                values["OpenChatStreams"] = int(capacity.active_streams)
        if self._db_gauges:
            try:
                async with asyncio.timeout(DB_TIMEOUT_SECONDS):
                    values.update(
                        await db_gauges(
                            self._session_factory,
                            now=now or datetime.now(timezone.utc),
                            include_members=self._include_members,
                        )
                    )
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 — 지표 실패로 서비스를 세우지 않는다
                logger.warning("gauges.db_failed", exc_info=True)
        return values

    async def emit_once(self) -> dict[str, int]:
        values = await self.collect()
        if values:
            metrics_logger.info(
                "%s", emf_line(self._namespace, values, timestamp_ms=int(time.time() * 1000))
            )
        return values

    async def _run(self) -> None:
        adopt_role("background")
        while True:
            await asyncio.sleep(self._interval)
            try:
                await self.emit_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                logger.warning("gauges.emit_failed", exc_info=True)

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        if not (self._stream_gauges or self._db_gauges):
            return
        _install_raw_handler()
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        self._task = None
