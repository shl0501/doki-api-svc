from typing import Optional

from pydantic import BaseModel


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
        )

    @classmethod
    async def from_models(
        cls, db, rows, member_id: Optional[int] = None, *, locale: str = "ko"
    ) -> list["CharacterCard"]:
        """사진과 관계 단계까지 채워서 만든다. 행마다 조회하면 N+1 이라 한 번에 모은다."""
        from app.services.character.profile_photo import profile_photo_urls
        from app.services.character.relationship import get_stages
        from app.services.character.profile_fields import localized_profile_fields

        ids = [c.id for c in rows]
        photos = await profile_photo_urls(db, ids)
        stages = await get_stages(db, member_id=member_id, character_ids=ids)
        names = await localized_profile_fields(db, ids, locale)
        return [
            cls.from_model(c, photos.get(c.id), stage=stages.get(c.id, 0), localized=names.get(c.id))
            for c in rows
        ]


class CharacterListResponse(BaseModel):
    characters: list[CharacterCard]
    next_cursor: Optional[str] = None
