"""관리자 계정의 일반 통화. 관계 원장과 일반 회원의 진행은 바꾸지 않는다."""

from sqlalchemy import select

from app.errors import DomainError
from app.models import CharacterStage, Member
from app.models.character.character_stage import StageMode


class NormalCallNotReady(DomainError):
    status_code = 409
    code = "NORMAL_CALL_NOT_READY"
    default_message = "아직 일반 통화를 준비 중인 캐릭터입니다."


async def enabled(db, member_id: int) -> bool:
    # 요청 본문/클라이언트가 보낸 이메일을 신뢰하지 않고 인증된 회원 행을 읽는다.
    member = await db.get(Member, member_id)
    return bool(
        member is not None
        and member.status == "active"
        and (member.email or "").casefold() == "owner@example.com"
    )


async def free_stage(db, character_id: int) -> CharacterStage | None:
    # 캐릭터 ID 목록을 두지 않아 이후 등록된 캐릭터에도 같은 규칙이 적용된다.
    return await db.scalar(
        select(CharacterStage)
        .where(
            CharacterStage.character_id == character_id,
            CharacterStage.mode == StageMode.FREE_CHAT,
            CharacterStage.turn_limit.is_(None),
        )
        .order_by(CharacterStage.stage_no)
        .limit(1)
    )
