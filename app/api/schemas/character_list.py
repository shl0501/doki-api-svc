from typing import Optional

from pydantic import BaseModel

from app.services.character.partner import Partner, partner_for_gender


class CharacterCard(BaseModel):
    id: int
    name: Optional[str]
    handle: Optional[str]
    description: Optional[str]
    audience_rating: str = "ALL"
    # 목록 아바타용. 없으면 클라이언트가 빈 자리를 그린다.
    profile_photo_url: Optional[str] = None
    # 이 회원과의 관계 단계. 비로그인이면 0.
    stage: int = 0
    # 성인 캐릭터를 이 회원이 아직 못 연다. 사진은 목록 축소본 그대로다(원본·영상은 원래 없다).
    locked: bool = False
    lock_reason: Optional[str] = None
    #: 홈 캐릭터 소개 한 줄에 쓰는 칸(2026-10-29). 옛 앱은 모르는 칸이라 읽지 않는다.
    tagline: Optional[str] = None
    age: Optional[str] = None
    job: Optional[str] = None
    #: 사진 위 딱지 글자("NEW"). 운영 설정 `home.new_character_ids` 가 정한다.
    badge: Optional[str] = None
    #: 홈 인기순(`sort=popular`)의 이번 주 순위(1부터). `home.ranking_enabled` 가 꺼져 있으면 비운다.
    rank: Optional[int] = None
    #: 지난주 대비 오른 칸 수(내려가면 음수, 그대로면 0). 지난주 통화가 없으면 비운다.
    rank_change: Optional[int] = None
    #: 이 캐릭터가 회원에게 어떤 연인인지 — `girlfriend` | `boyfriend`(`gender` 가 남자일 때).
    #: 앱은 이 값으로 "여자친구/남자친구" 문구를 고른다. 옛 앱은 모르는 칸이라 읽지 않는다.
    partner: Partner = "girlfriend"

    @classmethod
    def from_model(
        cls, c, profile_photo_url: Optional[str] = None, stage: int = 0,
        localized: dict[str, str] | None = None,
    ) -> "CharacterCard":
        return cls(
            id=c.id,
            name=(localized or {}).get("name") or c.name,
            handle=c.handle,
            description=(localized or {}).get("description") or c.description,
            audience_rating=c.audience_rating,
            profile_photo_url=profile_photo_url,
            stage=stage,
            tagline=(localized or {}).get("tagline") or c.tagline,
            age=c.age,
            job=(localized or {}).get("job") or c.job,
            partner=partner_for_gender(c.gender),
        )

    @classmethod
    async def from_models(
        cls, db, rows, member_id: Optional[int] = None, *, locale: str = "ko",
        adult_lock_reason: Optional[str] = None,
    ) -> list["CharacterCard"]:
        """사진과 관계 단계까지 채워서 만든다. 행마다 조회하면 N+1 이라 한 번에 모은다."""
        from app.services.character.profile_photo import profile_photo_urls
        from app.services.character.relationship import get_stages
        from app.services.character.profile_fields import localized_profile_fields

        ids = [c.id for c in rows]
        photos = await profile_photo_urls(db, ids)
        stages = await get_stages(db, member_id=member_id, character_ids=ids)
        names = await localized_profile_fields(db, ids, locale)
        cards = [
            cls.from_model(c, photos.get(c.id), stage=stages.get(c.id, 0), localized=names.get(c.id))
            for c in rows
        ]
        from app.services import app_settings

        new_ids = await app_settings.get(db, app_settings.HOME_NEW_CHARACTER_IDS)
        for card in cards:
            if card.id in new_ids:
                card.badge = "NEW"
        if adult_lock_reason is not None:
            for card in cards:
                if card.audience_rating == "ADULT":
                    card.locked = True
                    card.lock_reason = adult_lock_reason
        return cards


class CharacterListResponse(BaseModel):
    characters: list[CharacterCard]
    next_cursor: Optional[str] = None


class CharacterCategoryItem(BaseModel):
    #: `GET /characters?category=` 에 그대로 돌려보내는 값.
    key: str
    #: 요청 언어로 고른 화면 글자.
    label: str


#: 맨 앞 '전체' 칩 글자. 칩 행이 아니라서 언어별 값을 여기 둔다 — 앱은 받은 글자를 그린다.
ALL_CATEGORY_LABELS = {"ko": "전체", "en": "All", "ja": "すべて", "hi": "सभी", "es": "Todos", "yue": "全部"}


class CharacterCategoryListResponse(BaseModel):
    all_label: str
    #: 비면 앱은 칩 줄을 그리지 않는다. 칩을 전부 끄면 화면에서 칩이 사라진다.
    categories: list[CharacterCategoryItem]
