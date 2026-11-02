"""운영 로그를 JSON 한 줄로 stdout 에 내보낸다.

CloudWatch Logs Insights 는 `@message` 전체가 JSON 일 때만 필드를 자동
추출한다. 예전의 "텍스트 | JSON 꼬리" 포맷은 사람 눈에는 좋았지만 필드
쿼리(`filter requestId = ...`)가 불가능했다. chat-svc·voice-svc 와 같은
순수 JSON 한 줄로 맞추고, 필드 이름도 그쪽 관례(camelCase)로 통일한다.

허용목록은 그대로다: 호출부가 `extra=` 로 무엇을 넘기든 `_OPERATIONAL_FIELDS`
에 있는 것만 나간다 — 대화 내용·프롬프트가 로그로 새는 길을 구조로 막는다.
호출부는 여전히 snake_case 속성명을 쓰고, camelCase 변환은 출력 시점에만
일어난다.
"""

import json
import logging
import sys
from datetime import datetime, timezone

_OPERATIONAL_FIELDS = (
    "admitted",
    "character_id",
    "duration_ms",
    "error_code",
    "event",
    "event_id",
    "generation_job_id",
    "http_method",
    "member_id",
    "request_id",
    # 라우트 템플릿만 싣는다(`/api/v1/characters/{slug}`). 실제 경로는 싣지 않는다.
    "route",
    "run_id",
    "status",
    "status_code",
    "turn_id",
)


def _camel(name: str) -> str:
    head, *rest = name.split("_")
    return head + "".join(part.title() for part in rest)


_FIELD_KEYS = {name: _camel(name) for name in _OPERATIONAL_FIELDS}


class OperationalFormatter(logging.Formatter):
    """Render one JSON line with allowlisted operational fields."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "time": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for name, key in _FIELD_KEYS.items():
            value = getattr(record, name, None)
            if value is not None:
                payload[key] = value
        if record.exc_info:
            payload["error"] = self.formatException(record.exc_info)
        elif record.exc_text:
            payload["error"] = record.exc_text
        if record.stack_info:
            payload["stack"] = self.formatStack(record.stack_info)
        return json.dumps(
            payload,
            default=str,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )


def configure_logging(debug: bool) -> None:
    level = logging.DEBUG if debug else logging.INFO
    formatter = OperationalFormatter()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)
    logging.basicConfig(
        level=level,
        handlers=[handler],
        force=True,
    )

    logging.getLogger("uvicorn.access").setLevel(logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

    # uvicorn 은 lifespan 이 돌기 전에 자기 핸들러를 이미 설치했다. 그 핸들러를
    # 떼면 access 로그가 사라지므로, 포맷터만 갈아 끼워 같은 JSON 라인으로 맞춘다.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        for existing in logging.getLogger(name).handlers:
            existing.setFormatter(formatter)
