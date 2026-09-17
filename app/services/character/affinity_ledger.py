"""턴 칩(`assessment_ready`)을 회원×캐릭터 원장에 반영한다(Phase C Task 5, SDD 09 §10).

판정은 chat-svc 가 한다. 이 모듈은 chat-svc 가 낸 칩 하나를 `member_character` 에
옮길 뿐이고, 어휘·규칙 버전·이유 코드는 해석하지 않는다 — 넘어오는 값은 점수와 목표뿐이다.

**경계를 넘는 값은 절대 점수다.** 증감(±n)을 더하지 않는다 — 증감을 주고받으면 키 기록과
적용 사이의 크래시 창에서 이중 계상이 생긴다. `affinity_offset` 도 건드리지 않는다. 그
값은 통과한 챕터들의 목표 합이고 PASS 정산만 더한다(`relationship._record_affinity`).

멱등성은 두 가드가 지킨다. `affinity_run_id` 가 다르면 새 run 이므로(새 챕터 세션·
리트라이) 점수와 마지막 턴을 새 run 의 것으로 갈아 끼우고, 같으면 `affinity_last_turn`
단조 가드가 이미 반영한 턴 이하의 늦은 칩을 버린다.

정산은 점수와 offset 만 쓰고 `affinity_last_turn` 을 남기지 않는다. 그래서 그 값이
`None` 인 상태가 정상이고, 비교는 `is not None` 으로 감싼다.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.member.member_character import MemberCharacter


async def apply_turn_chip(
    db: AsyncSession,
    *,
    member_id: int,
    character_id: int,
    run_id: str,
    turn_no: int,
    score: int,
    target: int | None = None,
) -> bool:
    """칩 하나를 원장에 반영한다. 반영했으면 `True`, 버렸으면 `False`.

    정산 경로와 같은 쌍 잠금을 먼저 잡는다 — 중계가 정산과 다른 순서로 같은 행을 만지면
    `affinity_score` 와 `affinity_last_turn` 이 서로 다른 칩의 것이 될 수 있다.

    `target` 은 받되 원장에 쓰지 않는다. 칩 프레임에는 챕터 신원(`stage_uid`)이 없어서
    `affinity_stage_targets` 의 키를 지어낼 수 없다 — 그 키를 채우는 자리는 PASS 정산이다.
    """
    from app.services.conversation.finalization import lock_pair

    if isinstance(score, bool) or not isinstance(score, int):
        # 칩의 `affinity` 블록은 dict 인지만 확인하고 넘어온다. 점수 자리가 비어 있거나
        # 정수가 아니면 원장에 담을 값이 없다 — 0 으로 눌러 담지 않고 호출부가 로그를 남기게 한다.
        raise ValueError("chip score must be an integer")
    await lock_pair(db, member_id, character_id)
    row = await db.scalar(
        select(MemberCharacter)
        .where(
            MemberCharacter.member_id == member_id,
            MemberCharacter.character_id == character_id,
        )
        .execution_options(populate_existing=True)
    )
    if row is None:
        return False
    if row.affinity_run_id != run_id:
        # 새 run 이다 — 새 챕터 세션이거나 리트라이다. 옛 run 의 마지막 턴을 물려받지 않는다.
        row.affinity_score = score
        row.affinity_last_turn = turn_no
        row.affinity_run_id = run_id
        await db.flush()
        return True
    if row.affinity_last_turn is not None and turn_no <= row.affinity_last_turn:
        # 재전송이거나 늦게 도착한 옛 칩이다. 지금 값이 더 새것이므로 버린다.
        return False
    row.affinity_score = score
    row.affinity_last_turn = turn_no
    await db.flush()
    return True
