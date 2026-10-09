"""통화 턴에 붙는 카메라 관찰(`observation`)을 검사해 chat-svc 로 넘길 모양만 남긴다.

관찰 계약 v1(ondevice-observation-handoff `observation-contract-v1.json`)에서 api-svc 의
몫은 **검증만** 이다. 해석·문구는 chat-svc 가 하고, 여기서는 닫힌 어휘·범위·크기를 지키지
않는 것을 버린다. 그래서 규칙은 셋이다.

- 관찰은 덤이다. 무엇이 틀려도 턴을 422 로 막지 않는다 — 버리고 대화는 그대로 간다.
  잘못된 항목은 그 항목만, 모양 자체가 틀리면(`v`·`camera`·`items`) 관찰 전체를 버린다.
- 고치지 않는다. 범위를 넘은 값을 잘라 맞추면 기기가 보내지 않은 사실을 만드는 셈이라
  잘라 쓰지 않고 그 항목을 버린다.
- 남기지 않는다. 얼굴·손·소리에 관한 사실이라 DB·이력·로그 어디에도 내용을 적지 않는다.
  로그에는 버린 이유 코드와 개수만 남는다.

허용 어휘는 `observation_contract.json` 에 옮겨 두었다. 계약에 키가 늘면(같은 v1 안의 추가)
그 파일을 다시 뽑는다 — 모르는 키는 버리므로 옛 서버도 안전하다.
"""

from __future__ import annotations

import json
import logging
import math
from functools import cache
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_CONTRACT_PATH = Path(__file__).with_name("observation_contract.json")

#: `presence.absent` 와 함께 올 수 없는 묶음. 사람이 화면에 없는데 그 사람의 얼굴·손·자세를
#: 말하면 모순이다. 계약의 status_rules 그대로다(eyes·brows 포함).
_ABSENT_EXCLUDED_PREFIXES = (
    "face.",
    "eyes.",
    "brows.",
    "head.",
    "hand.",
    "hands.",
    "body.",
    "position.",
)
_MULTIPLE_PEOPLE = "status.multiple_people"
_ABSENT = "presence.absent"


@cache
def contract() -> dict[str, Any]:
    """옮겨 둔 계약 부분. 한 번만 읽는다."""
    return json.loads(_CONTRACT_PATH.read_text(encoding="utf-8"))


def _is_number(value: object) -> bool:
    # bool 은 int 의 하위형이라 따로 막는다 — `true` 가 1초로 읽히면 안 된다.
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _in_range(value: object, bounds: list[float]) -> bool:
    return _is_number(value) and bounds[0] <= value <= bounds[1]


def _int_in_range(value: object, bounds: list[int]) -> bool:
    return _is_int(value) and bounds[0] <= value <= bounds[1]


def _valid_item(item: object) -> bool:
    """항목 하나가 계약을 지키는가. 하나라도 어기면 그 항목만 버린다."""
    spec = contract()
    if not isinstance(item, dict):
        return False
    if any(field not in spec["item_fields"] for field in item):
        return False
    key = item.get("key")
    if not isinstance(key, str) or key not in spec["keys"]:
        return False
    key_spec = spec["keys"][key]
    key_fields = key_spec.get("fields", ())
    limits = spec["limits"]

    if not _in_range(item.get("ago_s"), limits["ago_s"]):
        return False
    for_s = item.get("for_s")
    if for_s is not None:
        # 사건(event)은 순간이라 지속 시간이 없다.
        if key_spec["kind"] == "event" or not _in_range(for_s, limits["for_s"]):
            return False
    side = item.get("side")
    if side is not None and ("side" not in key_fields or side not in spec["side"]):
        return False
    where = item.get("where")
    if where is not None and ("where" not in key_fields or where not in spec["where"]):
        return False
    count = item.get("count_5m")
    if count is not None and (
        not key_spec.get("countable") or not _int_in_range(count, limits["count_5m"])
    ):
        return False
    gap = item.get("gap_s")
    if gap is not None and (
        "gap_s" not in key_fields or not _int_in_range(gap, limits["gap_s"])
    ):
        return False
    for flag in ("weak", "repeat"):
        value = item.get(flag)
        if value is not None and not isinstance(value, bool):
            return False
    return True


def _apply_status_rules(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """계약의 status 규칙을 서버에서도 한 번 더 건다.

    기기가 지키기로 한 규칙이지만, 어긴 페이로드가 오면 여러 사람이 찍힌 화면의 얼굴 사실이
    chat-svc 까지 간다. 그 경우만큼은 받는 쪽에서 막는다.
    """
    multiple = [item for item in items if item["key"] == _MULTIPLE_PEOPLE]
    if multiple:
        return multiple[:1]
    if any(item["key"] == _ABSENT for item in items):
        return [
            item
            for item in items
            if not item["key"].startswith(_ABSENT_EXCLUDED_PREFIXES)
        ]
    return items


def _drop(reason: str) -> None:
    # 내용은 남기지 않는다. 이유 코드만 — 집계용이다.
    logger.warning("chat_stream.observation_dropped reason=%s", reason)


def sanitize_observation(raw: object) -> dict[str, Any] | None:
    """요청에 실린 관찰을 chat-svc 로 넘길 v1 모양으로 줄인다. 넘길 것이 없으면 None.

    None 은 "관찰 없음" 과 같다 — 카메라가 꺼져 있거나, 남은 항목이 없거나, 모양이 틀렸을 때.
    이 함수는 예외를 내지 않는다. 턴을 막는 일은 관찰 때문에 일어나면 안 된다.
    """
    if raw is None:
        return None
    try:
        return _sanitize(raw)
    except Exception:  # noqa: BLE001 — 관찰 때문에 턴이 깨지면 안 된다
        _drop("error")
        return None


def _sanitize(raw: object) -> dict[str, Any] | None:
    spec = contract()
    try:
        size = len(
            json.dumps(raw, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        )
    except (TypeError, ValueError):
        _drop("not_json")
        return None
    if size > spec["limits"]["max_payload_bytes"]:
        _drop("oversize")
        return None
    if not isinstance(raw, dict):
        _drop("not_object")
        return None
    version = raw.get("v")
    if not _is_int(version) or version != spec["v"]:
        _drop("version")
        return None
    camera = raw.get("camera")
    if camera not in spec["camera"]:
        _drop("camera")
        return None
    if camera != "on":
        # 꺼짐·거부는 정상이다. 관찰이 없는 턴과 똑같이 다룬다(로그도 남기지 않는다).
        return None
    items = raw.get("items")
    if not isinstance(items, list):
        _drop("items")
        return None
    if len(items) > spec["limits"]["max_items"]:
        _drop("too_many_items")
        return None

    kept = [item for item in items if _valid_item(item)]
    if len(kept) != len(items):
        logger.warning(
            "chat_stream.observation_items_dropped dropped=%d kept=%d",
            len(items) - len(kept),
            len(kept),
        )
    kept = _apply_status_rules(kept)
    if not kept:
        return None
    # 최상위의 모르는 필드는 넘기지 않는다. 항목은 받은 그대로 넘긴다(고치지 않는다).
    return {"v": spec["v"], "camera": "on", "items": [dict(item) for item in kept]}
