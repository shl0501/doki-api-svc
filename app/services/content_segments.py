"""회원 무리별 콘텐츠 노출(`content.segments`).

같은 캐릭터·쇼츠라도 누구에게 보일지를 배포 없이 정한다. 운영자가 백오피스에서 JSON 한 행을
고치면 30초 안에 모든 프로세스에 반영된다(`app_settings.CACHE_TTL_SECONDS`).

    {
      "preview_member_ids": [12, 34],
      "pilot_member_ids": [78],
      "new_member_ids": [56],
      "new_member_since": "2026-11-10T00:00:00+09:00",
      "characters": {"8": "new", "20": "pilot"},
      "shorts": {"105": "preview"}
    }

- `preview`: `preview_member_ids` 회원(관리자·테스터)에게만 보인다.
- `pilot`: `pilot_member_ids` 회원(파일럿 테스터)과 미리보기 회원에게만 보인다. 파일럿 회원은
  이 콘텐츠만 더 볼 뿐 `preview` 콘텐츠는 보지 못하고, 신규·기존 구분도 가입 시각대로 따른다.
- `new`: `new_member_since` 이후 가입한 회원에게만 보인다. 기준이 없으면 아무도 신규가 아니다.
- `existing`: 그 전에 가입한 회원에게만 보인다 — 신규에게서 감춘다.
- `new_member_ids`: 가입 시각과 상관없이 신규로 보는 회원(심사·점검용 계정 등).

적지 않은 콘텐츠는 모두에게 보인다. 미리보기 회원은 무엇이든 본다. 로그인하지 않은 요청은
아직 가입 전이므로 신규로 본다.

**노출만이다.** `character.hidden_ids` 와 같다 — 목록·탐색·검색·피드에서 빼고, 상세 조회·
통화·이미 산 편의 재생은 막지 않는다. 기존 사용자가 산 것과 진행 중인 스토리는 그대로 남는다.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.member.member import Member
from app.services.client_platform import client_is_android

AUDIENCE_PREVIEW = "preview"
AUDIENCE_PILOT = "pilot"
AUDIENCE_NEW = "new"
AUDIENCE_EXISTING = "existing"
AUDIENCES = (AUDIENCE_PREVIEW, AUDIENCE_PILOT, AUDIENCE_NEW, AUDIENCE_EXISTING)


@dataclass(frozen=True)
class Segments:
    preview_member_ids: frozenset[int] = frozenset()
    pilot_member_ids: frozenset[int] = frozenset()
    new_member_ids: frozenset[int] = frozenset()
    new_member_since: datetime | None = None
    characters: dict[int, str] = field(default_factory=dict)
    shorts: dict[int, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Hidden:
    """이 요청에서 목록·피드에서 뺄 id."""

    character_ids: frozenset[int] = frozenset()
    shorts_ids: frozenset[int] = frozenset()


def _audience_map(value: object, name: str) -> dict[int, str]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be an object of id -> audience")
    result: dict[int, str] = {}
    for raw_id, audience in value.items():
        content_id = int(raw_id)
        if content_id <= 0:
            raise ValueError(f"{name} ids must be positive")
        if audience not in AUDIENCES:
            raise ValueError(f"{name}[{raw_id}] must be one of {', '.join(AUDIENCES)}")
        result[content_id] = audience
    return result


def _member_ids(value: dict, name: str) -> list[int]:
    members = value.get(name) or []
    if not isinstance(members, list) or any(
        not isinstance(m, int) or isinstance(m, bool) or m <= 0 for m in members
    ):
        raise ValueError(f"{name} must be a list of positive member ids")
    return members


def parse_segments(raw: str) -> Segments:
    """`content.segments` 값. 빈 객체 `{}` 는 아무것도 가르지 않는다."""
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("must be a JSON object")
    unknown = set(value) - {
        "preview_member_ids", "pilot_member_ids", "new_member_ids", "new_member_since",
        "characters", "shorts",
    }
    if unknown:
        # 오타 난 키가 조용히 무시되면 감추려던 콘텐츠가 그대로 나간다.
        raise ValueError(f"unknown keys: {', '.join(sorted(unknown))}")
    members = _member_ids(value, "preview_member_ids")
    pilot_members = _member_ids(value, "pilot_member_ids")
    new_members = _member_ids(value, "new_member_ids")
    since_raw = value.get("new_member_since")
    since = None
    if since_raw is not None:
        since = datetime.fromisoformat(str(since_raw))
        if since.tzinfo is None:
            raise ValueError("new_member_since needs a timezone, e.g. 2026-11-10T00:00:00+09:00")
    return Segments(
        preview_member_ids=frozenset(members),
        pilot_member_ids=frozenset(pilot_members),
        new_member_ids=frozenset(new_members),
        new_member_since=since,
        characters=_audience_map(value.get("characters"), "characters"),
        shorts=_audience_map(value.get("shorts"), "shorts"),
    )


def _visible(audience: str, *, preview: bool, pilot: bool, is_new: bool) -> bool:
    if preview:
        return True
    if audience == AUDIENCE_PILOT:
        return pilot
    if audience == AUDIENCE_PREVIEW:
        return False
    if audience == AUDIENCE_NEW:
        return is_new
    return not is_new


def hidden_for_viewer(
    segments: Segments, *, member_id: int | None, joined_at: datetime | None
) -> Hidden:
    if not segments.characters and not segments.shorts:
        return Hidden()
    preview = member_id is not None and member_id in segments.preview_member_ids
    pilot = member_id is not None and member_id in segments.pilot_member_ids
    if member_id is None or member_id in segments.new_member_ids:
        is_new = True
    elif segments.new_member_since is None or joined_at is None:
        is_new = False
    else:
        if joined_at.tzinfo is None:
            # SQLite 테스트와 옛 행은 시간대 없이 온다. 저장은 UTC 다.
            joined_at = joined_at.replace(tzinfo=timezone.utc)
        is_new = joined_at >= segments.new_member_since
    return Hidden(
        character_ids=frozenset(
            cid for cid, aud in segments.characters.items()
            if not _visible(aud, preview=preview, pilot=pilot, is_new=is_new)
        ),
        shorts_ids=frozenset(
            sid for sid, aud in segments.shorts.items()
            if not _visible(aud, preview=preview, pilot=pilot, is_new=is_new)
        ),
    )


async def hidden_content(db: AsyncSession, member_id: int | None) -> Hidden:
    """이 회원의 목록·피드에서 뺄 캐릭터·쇼츠 id.

    행이 없거나 틀리면 `character.hidden_ids` 처럼 실패한다(ADR-0026). 틀린 값은 백오피스 저장
    단계에서 먼저 막힌다(`app_settings.check_admin_value`).
    """
    from app.services import app_settings

    segments = await app_settings.get(db, app_settings.CONTENT_SEGMENTS)
    if client_is_android():
        try:
            cohorts_enabled = await app_settings.get(db, app_settings.ANDROID_CONTENT_COHORTS_ENABLED)
        except app_settings.AppSettingError:
            cohorts_enabled = True
        if not cohorts_enabled:
            # 웹·iOS의 운영 JSON은 그대로 두고 이 요청에서만 신규·기존 분기를 무시한다.
            segments = replace(
                segments,
                characters={k: v for k, v in segments.characters.items() if v not in (AUDIENCE_NEW, AUDIENCE_EXISTING)},
                shorts={k: v for k, v in segments.shorts.items() if v not in (AUDIENCE_NEW, AUDIENCE_EXISTING)},
                new_member_since=None,
                new_member_ids=frozenset(),
            )
    if not segments.characters and not segments.shorts:
        return Hidden()
    joined_at = None
    if (
        member_id is not None
        and segments.new_member_since is not None
        and member_id not in segments.new_member_ids
    ):
        joined_at = await db.scalar(select(Member.created_at).where(Member.id == member_id))
    return hidden_for_viewer(segments, member_id=member_id, joined_at=joined_at)
