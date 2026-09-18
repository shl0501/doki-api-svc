"""턴 칩이 원장에 남기는 것 (Phase C Task 5, SDD 09 §10).

칩(`assessment_ready`)이 싣고 오는 값은 **절대 점수**다. api-svc 는 그 점수를
`member_character.affinity_score` 에 그대로 쓴다 — 증감을 더하지 않는다. 증감을
주고받으면 키 기록과 적용 사이의 크래시 창에서 이중 계상이 생긴다(쌍 단위 확정 설계).

**멱등성이 이 파일의 주제다.** 같은 칩이 두 번 와도, 늦게 도착한 옛 칩이 와도 원장은
흔들리지 않는다. 그 문은 두 가드가 닫는다 — `affinity_run_id`(다르면 새 run)와
`affinity_last_turn`(이미 반영한 턴 이하는 버린다).

Task 2 의 정산은 점수와 offset 만 쓰고 `affinity_last_turn` 을 남기지 않는다. 그래서
칩이 `None` 과 비교하는 문을 넘지 않도록 `is not None` 가드가 필요하다.
"""

import pytest
from sqlalchemy import func, select

from app.models import Character, Member, MemberCharacter
from app.services.character import affinity_ledger

pytestmark = pytest.mark.asyncio


async def _pair(
    db,
    *,
    affinity_score: int = 0,
    affinity_offset: int = 0,
    affinity_stage_targets: dict | None = None,
    affinity_last_turn: int | None = None,
    affinity_run_id: str | None = None,
) -> tuple[int, int]:
    """회원·캐릭터 한 쌍과 그 원장 행. 기본값은 정산만 지나간 상태(칩 없음)다."""
    character = Character(name="비비안", handle="vivian")
    member = Member(nickname="tester", status="active", email="t@example.com")
    db.add_all([character, member])
    await db.flush()
    db.add(
        MemberCharacter(
            member_id=member.id,
            character_id=character.id,
            affinity_score=affinity_score,
            affinity_offset=affinity_offset,
            affinity_stage_targets=affinity_stage_targets,
            affinity_last_turn=affinity_last_turn,
            affinity_run_id=affinity_run_id,
        )
    )
    await db.flush()
    return member.id, character.id


async def _chip(
    db,
    member_id: int,
    character_id: int,
    *,
    run_id: str = "run-1",
    turn_no: int,
    score: int,
    target: int | None = None,
) -> bool:
    return await affinity_ledger.apply_turn_chip(
        db,
        member_id=member_id,
        character_id=character_id,
        run_id=run_id,
        turn_no=turn_no,
        score=score,
        target=target,
    )


async def _row(db) -> MemberCharacter | None:
    return await db.scalar(
        select(MemberCharacter).execution_options(populate_existing=True)
    )


async def test_a_chip_writes_the_absolute_score_and_its_turn(db):
    """정산만 지나간 run(`affinity_last_turn is None`)에 첫 칩이 온다.

    비교 전에 `None` 을 걸러내지 않으면 `turn_no <= None` 이 되어 파이썬에서
    `TypeError` 가 난다 — Task 2 의 정산은 `affinity_last_turn` 을 남기지 않는다.
    """
    member_id, character_id = await _pair(
        db, affinity_score=10, affinity_run_id="run-1", affinity_last_turn=None
    )

    assert (
        await _chip(db, member_id, character_id, turn_no=3, score=42) is True
    )

    row = await _row(db)
    assert row.affinity_score == 42
    assert row.affinity_last_turn == 3
    assert row.affinity_run_id == "run-1"


async def test_replaying_the_same_turn_keeps_the_ledger_unchanged(db):
    """멱등성의 핵심 — 같은 (run, turnNo) 칩이 다시 와도 값이 변하지 않는다."""
    member_id, character_id = await _pair(db)
    await _chip(db, member_id, character_id, turn_no=3, score=42)

    assert (
        await _chip(db, member_id, character_id, turn_no=3, score=99) is False
    )

    row = await _row(db)
    assert row.affinity_score == 42
    assert row.affinity_last_turn == 3


async def test_a_late_chip_with_a_smaller_turn_is_discarded(db):
    """늦게 도착한 옛 칩이 새 점수를 덮어쓰면 안 된다."""
    member_id, character_id = await _pair(db)
    await _chip(db, member_id, character_id, turn_no=4, score=50)

    assert (
        await _chip(db, member_id, character_id, turn_no=2, score=99) is False
    )

    row = await _row(db)
    assert row.affinity_score == 50
    assert row.affinity_last_turn == 4


async def test_a_later_turn_overwrites_with_the_absolute_score(db):
    """절대값으로 덮어쓴다 — 50 다음의 70 은 120 이 아니라 70 이다."""
    member_id, character_id = await _pair(db)
    await _chip(db, member_id, character_id, turn_no=1, score=50)

    assert (
        await _chip(db, member_id, character_id, turn_no=2, score=70) is True
    )

    row = await _row(db)
    assert row.affinity_score == 70
    assert row.affinity_last_turn == 2


async def test_a_new_run_restarts_the_score_from_the_chip(db):
    """새 챕터 세션·리트라이는 0 에서 다시 센다.

    run 이 바뀌면 점수도 마지막 턴도 새 run 의 것으로 갈아 끼운다 — 옛 run 의
    `affinity_last_turn` 이 크다고 새 run 의 첫 칩이 버려지면 안 된다.
    """
    member_id, character_id = await _pair(db)
    await _chip(db, member_id, character_id, run_id="run-1", turn_no=9, score=92)

    assert (
        await _chip(db, member_id, character_id, run_id="run-2", turn_no=1, score=5)
        is True
    )

    row = await _row(db)
    assert row.affinity_score == 5
    assert row.affinity_last_turn == 1
    assert row.affinity_run_id == "run-2"

    # 새 run 안에서도 단조 가드는 살아 있다.
    assert (
        await _chip(db, member_id, character_id, run_id="run-2", turn_no=1, score=99)
        is False
    )
    assert (await _row(db)).affinity_score == 5


async def test_a_chip_never_touches_the_offset_or_the_stage_targets(db):
    """offset 은 통과한 챕터 목표의 합이다. 칩은 그 값을 건드리지 않는다.

    칩 프레임에는 챕터 신원(`stage_uid`)이 없어 `affinity_stage_targets` 의 키를
    지어낼 수 없다. `target` 을 받아도 원장에는 쓰지 않는다.
    """
    targets = {"11111111-1111-4111-8111-111111111111": 60}
    member_id, character_id = await _pair(
        db, affinity_offset=60, affinity_stage_targets=targets
    )

    assert (
        await _chip(db, member_id, character_id, turn_no=2, score=42, target=90)
        is True
    )

    row = await _row(db)
    assert row.affinity_offset == 60
    assert row.affinity_stage_targets == targets


async def test_a_chip_without_a_pair_row_writes_nothing(db):
    """행이 없으면 만들지 않는다 — 턴을 시작한 쪽이 이미 만들어 뒀다."""
    assert (
        await _chip(db, 4242, 2424, turn_no=1, score=42) is False
    )
    assert await db.scalar(select(func.count()).select_from(MemberCharacter)) == 0


async def test_registering_a_new_run_resets_the_score_and_the_stale_turn_guard(db):
    """새 run 등록이 점수를 0 으로 되돌리고 옛 단조 가드까지 지운다.

    옛 run 이 남긴 `affinity_last_turn`(예: 9)을 지우지 않으면 새 run 의 첫 칩
    (turnNo=1)이 단조 가드에 걸려 버려진다 — 리셋은 두 필드를 함께 되돌려야 한다.
    """
    member_id, character_id = await _pair(
        db, affinity_score=55, affinity_run_id="run-1", affinity_last_turn=9
    )

    assert (
        await affinity_ledger.register_run_ledger(
            db, member_id=member_id, character_id=character_id, run_id="run-2"
        )
        is True
    )

    row = await _row(db)
    assert (row.affinity_score, row.affinity_last_turn, row.affinity_run_id) == (
        0,
        None,
        "run-2",
    )
    assert (
        await _chip(db, member_id, character_id, run_id="run-2", turn_no=1, score=12)
        is True
    )
    row = await _row(db)
    assert row.affinity_score == 12 and row.affinity_last_turn == 1


async def test_registering_the_run_already_on_the_ledger_resets_nothing(db):
    """같은 run 의 재등록은 진행 중 점수를 지우지 않는다(멱등)."""
    member_id, character_id = await _pair(
        db, affinity_score=30, affinity_run_id="run-1", affinity_last_turn=4
    )

    assert (
        await affinity_ledger.register_run_ledger(
            db, member_id=member_id, character_id=character_id, run_id="run-1"
        )
        is False
    )

    row = await _row(db)
    assert (row.affinity_score, row.affinity_last_turn, row.affinity_run_id) == (
        30,
        4,
        "run-1",
    )
