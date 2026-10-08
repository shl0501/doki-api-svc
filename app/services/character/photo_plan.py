"""채팅 턴에서 사진을 보낼지, 보낸다면 어떤 것을 보낼지 정한다.

통화 화면의 playback.py와 같은 자리에 있는 모듈이다. 다른 점은 "보낼지 말지"를
먼저 판정한다는 것이다. 통화는 매 턴 무언가를 재생해야 하지만(빈 화면보다 낫다),
채팅은 사진이 없는 턴이 기본이다. 매 턴 사진이 오면 값이 떨어진다.

고르는 신호는 호출부가 넘기는 situation_tags·emotion이다. 사진을 고르려고
LLM을 부르지 않는다. 무드 판정은 playback.mood_for_turn을 그대로 쓴다 — 통화 클립과
채팅 사진이 같은 무드 어휘를 쓰게 하려는 것이다.
"""

from __future__ import annotations

import random
import re
from typing import Any, Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character_photo import (
    CharacterPhoto,
    PhotoAccessTier,
    PhotoStatus,
)
from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_media import ChattingMedia
from app.models.media.file_store import FileStore
from app.services import app_settings
from app.services.character.playback import mood_for_turn
from app.services.character.photo import ORIGINAL, unlocked_photo_ids
from app.services.media.blur import blurred_thumb_urls
from app.services.pricing import viewer_pays_nothing
from app.services.web_free import photo_unlock_is_free
from app.services.storage import s3 as storage

# 태그로 막지 않는다. 사진은 상품이고, 맥락이 어떻든 아직 안 본 사진이 남아 있으면
# 보내는 쪽이 이득이다. 처음에는 다툼·위로 맥락을 막았는데(몰입감 근거), 실측에서
# 유저가 "사진 보내봐"라고 직접 요구한 턴이 boundary_test 로 분류돼 막혔다 —
# 사진을 가장 원하는 순간을 가장 확실하게 막는 규칙이었다.
BLOCKED_TAGS: frozenset[str] = frozenset()

# 쿨다운은 운영 설정 `photo.cooldown_turns` 다(0 = 매 턴 발송).
#
# 중복 제외가 방 단위라 한 방에서 나갈 수 있는 사진은 캐릭터가 가진 장수가 전부다.
# 쿨다운은 총량을 줄이지 않고 소진 속도만 정한다 — 0이면 초반 몇 턴에 다 쓰고 그 뒤로는
# 사진이 없는 방이 된다. 운영에서는 이 값을 올려 잡는다.

# 유저가 사진을 직접 요구하면 쿨다운을 무시한다. 대놓고 달라는 순간이 전환이 가장
# 잘 되는 지점이라, 여기서 막으면 손해가 크다.
PHOTO_REQUEST_PATTERN = re.compile(
    r"(사진|셀카|셀피|이미지|얼굴).{0,6}(보내|보여|줘|줄래|올려|없어|찍)"
    r"|(보내|보여)\s*줘.{0,4}(사진|셀카)"
    r"|(사진|셀카|셀피|이미지)\s*좀",
)

PHOTO_MESSAGE_TYPE = "photo"


async def _turns_since_last_photo(db: AsyncSession, room_id: int) -> int | None:
    """마지막 사진 이후 쌓인 텍스트 턴 수. 사진을 보낸 적이 없으면 None."""
    last_photo_id = await db.scalar(
        select(ChattingHistory.id)
        .where(
            ChattingHistory.chatting_room_id == room_id,
            ChattingHistory.message_type == PHOTO_MESSAGE_TYPE,
        )
        .order_by(ChattingHistory.id.desc())
        .limit(1)
    )
    if last_photo_id is None:
        return None
    count = await db.scalar(
        select(func.count())
        .select_from(ChattingHistory)
        .where(
            ChattingHistory.chatting_room_id == room_id,
            ChattingHistory.message_type == "text",
            ChattingHistory.id > last_photo_id,
        )
    )
    return int(count or 0)


async def _sent_photo_media_ids(db: AsyncSession, room_id: int) -> set[int]:
    """이 방에 이미 보낸 사진의 media_id. 같은 사진을 두 번 보내지 않기 위한 것이다."""
    rows = await db.scalars(
        select(ChattingMedia.media_id)
        .join(ChattingHistory, ChattingHistory.id == ChattingMedia.chatting_history_id)
        .where(ChattingHistory.chatting_room_id == room_id)
    )
    return set(rows)


def _should_consider(situation_tags: Sequence[str]) -> bool:
    return not (set(situation_tags) & BLOCKED_TAGS)


def is_photo_request(message: str | None) -> bool:
    """유저가 사진을 직접 요구한 턴인지. 이때는 쿨다운을 건너뛴다."""
    return bool(message) and PHOTO_REQUEST_PATTERN.search(message) is not None


async def plan_photo(
    db: AsyncSession,
    character_id: int,
    room_id: int,
    *,
    member_id: int | None,
    emotion: str | None,
    situation_tags: Sequence[str] = (),
    user_message: str | None = None,
    cooldown_turns: int | None = None,
    seed: int | None = None,
) -> dict[str, Any] | None:
    """이번 턴에 붙일 사진 하나. 보내지 않기로 했으면 None.

    게이트는 쿨다운과 후보 존재 둘뿐이다. 유저가 사진을 직접 요구한 턴은 쿨다운도
    건너뛴다 — 남은 사진이 있는 한 요구에는 응한다.
    """
    if not _should_consider(situation_tags):
        return None

    cooldown = (
        await app_settings.get(db, app_settings.PHOTO_COOLDOWN_TURNS)
        if cooldown_turns is None
        else cooldown_turns
    )
    if cooldown > 0 and not is_photo_request(user_message):
        since = await _turns_since_last_photo(db, room_id)
        if since is not None and since < cooldown:
            return None

    mood = mood_for_turn(emotion, situation_tags)
    sent = await _sent_photo_media_ids(db, room_id)

    rows = list(
        (
            await db.execute(
                select(CharacterPhoto, FileStore)
                .join(FileStore, FileStore.media_id == CharacterPhoto.media_id)
                .where(
                    CharacterPhoto.character_id == character_id,
                    CharacterPhoto.status == PhotoStatus.LIVE,
                    FileStore.variant_type == ORIGINAL,
                )
            )
        ).all()
    )
    candidates = [(p, f) for p, f in rows if p.media_id not in sent]
    if not candidates:
        return None

    # 무드가 맞는 것을 우선한다. 없으면 무드는 포기한다 — playback._pick과 같은 태도다.
    same_mood = [(p, f) for p, f in candidates if (p.mood or mood) == mood]
    pool = same_mood or candidates

    # 같은 시나리오 안에서는 sort_order를 지켜 내보낸다. 배경·의상·머리 상태 같은
    # 연속성이 뒤집히지 않게 하려는 것이다.
    pool.sort(key=lambda pf: (pf[0].scenario, pf[0].sort_order or 0, pf[0].id))
    scenario = random.Random(seed).choice(sorted({p.scenario for p, _ in pool}))
    in_scenario = [(p, f) for p, f in pool if p.scenario == scenario]
    photo, fs = in_scenario[0]

    unlocked = await unlocked_photo_ids(db, member_id)
    # 해외 접속자 무료면 해금 기록 없이 연다(가격 0).
    # 웹은 잠금은 그대로 두고 가격만 0 으로 낸다 — 0 크레딧 해금이 행을 남겨 연다(`web_free`).
    free = await viewer_pays_nothing(db)
    is_paid = photo.access_tier == PhotoAccessTier.PAID
    locked = is_paid and not free and photo.id not in unlocked

    return {
        "photo_id": photo.id,
        "photo_key": photo.photo_key,
        "media_id": photo.media_id,
        "title": photo.title,
        "scenario": photo.scenario,
        "mood": photo.mood,
        "locked": locked,
        "unlock_cost": 0 if (free or photo_unlock_is_free()) and is_paid else photo.unlock_cost,
        # 잠긴 사진의 원본 주소는 어느 클라이언트에도 주지 않는다 — 주소를 받으면 본 것이다.
        # 대신 흐린 사본을 준다(없으면 None, 클라이언트는 자리 표시만 그린다).
        "url": None if locked else storage.media_url(fs.key),
        "preview_url": (
            (await blurred_thumb_urls(db, [photo.media_id])).get(photo.media_id) if locked else None
        ),
    }
