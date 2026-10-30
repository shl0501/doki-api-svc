"""어느 통화 단계가 이 회원에게 열렸는지.

캐릭터 상세의 `stages[].unlocked` 와 통화 클립 조회(`/call-clips`·`/followup-clip`·`/special-clips`)가
같은 판정을 쓴다. 아직 못 본 단계의 모습(옷·장소)을 미리 보여 주면 안 된다(ADR-0016 §3) —
화면만 막으면 요청 값을 고친 클라이언트가 그 단계 세트를 받는다.
"""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character_clip import CharacterClip, ClipStage
from app.models.character.character_stage import CharacterStage, StageMode
from app.services import app_settings
from app.services.character.relationship import get_stage


async def available_stage_numbers(db: AsyncSession, character_id: int) -> list[int]:
    """실제로 세트가 있는 단계(오름차순).

    클립이 한 편뿐인 단계(서지안 2단계처럼 자산이 덜 올라온 자리)를 목록에 넣으면 빈 통화로
    들어가므로 최소 편수로 거른다. 대기·말하기만 있고 감정 클립이 없으면 통화가 성립하지
    않는다(`stage.min_clips`).
    """
    min_clips = await app_settings.get(db, app_settings.STAGE_MIN_CLIPS)
    return list(
        (
            await db.execute(
                select(CharacterStage.stage_no)
                .select_from(CharacterClip)
                .join(CharacterStage, CharacterStage.id == CharacterClip.character_stage_id)
                .where(
                    CharacterStage.character_id == character_id,
                    CharacterClip.status == "live",
                )
                .group_by(CharacterStage.stage_no)
                .having(func.count(CharacterClip.id) >= min_clips)
                .order_by(CharacterStage.stage_no)
            )
        ).scalars()
    )


def open_stage_numbers(stage_modes: dict[int, str], cleared: int) -> set[int]:
    """열린 단계 번호. `stage_modes` 는 세트가 있는 단계 -> `character_stage.mode`.

      관계 단계  cleared 는 깬 단계 수다. 깬 곳의 다음 단계까지 열고, 첫 단계는 늘 연다.
      특전      관계 단계를 전부 깬 뒤에 열린다 — 여자친구 이후의 자리다.
    """
    relationship_top = max(
        (n for n, mode in stage_modes.items() if mode != StageMode.FREE_CHAT), default=0
    )
    unlocked_relationship_top = min(cleared + 1, relationship_top)
    return {
        n
        for n, mode in stage_modes.items()
        if (
            cleared >= relationship_top
            if mode == StageMode.FREE_CHAT
            else n <= unlocked_relationship_top
        )
    }


async def cap_to_open_stage(
    db: AsyncSession, *, member_id: int | None, character_id: int, stage: int
) -> int:
    """요청 단계를 이 회원에게 열린 가장 높은 단계 아래로 내린다.

    거절하지 않고 내린다 — 세트가 없는 단계를 아래로 내리는 `resolve_stage` 와 같은 뜻이고,
    응답의 `stage` 가 실제로 준 단계를 알린다. 열린 단계가 하나도 없으면(세트가 덜 올라온
    캐릭터) 첫 단계다.
    """
    available = await available_stage_numbers(db, character_id)
    modes = dict(
        (
            await db.execute(
                select(CharacterStage.stage_no, CharacterStage.mode).where(
                    CharacterStage.character_id == character_id,
                    CharacterStage.stage_no.in_(available),
                )
            )
        ).all()
    )
    cleared = await get_stage(db, member_id=member_id, character_id=character_id)
    opened = open_stage_numbers(modes, cleared)
    return min(stage, max(opened, default=ClipStage.MIN))
