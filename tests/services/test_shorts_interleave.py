"""웹 숏츠 피드의 유료 편 끼우기 — DB 없이 엮는 규칙만 본다."""

from dataclasses import dataclass
from datetime import datetime, timezone

from app.services.shorts.interleave import (
    GAP_MAX,
    GAP_MIN,
    MixState,
    interleave,
    is_mix_cursor,
    mix_seed,
    paid_gap,
)


@dataclass
class Row:
    id: int
    sort_order: int = 0
    paid: bool = False


def _streams(free_count: int, paid_count: int):
    free = [Row(id=1000 - i) for i in range(free_count)]
    paid = [Row(id=500 - i, paid=True) for i in range(paid_count)]
    return free, paid


def _page_through(free, paid, *, seed: int, limit: int) -> list[Row]:
    """커서를 따라 끝까지 넘긴다. 각 장은 DB 처럼 '위치 다음 limit+1 편'만 받는다."""
    state = MixState.start(seed)
    seen: list[Row] = []
    for _ in range(100):
        def after(rows, pos):
            if pos is None:
                return rows
            return [r for r in rows if (r.sort_order, r.id) < pos]

        f = after(free, state.free_after)[: limit + 1]
        p = after(paid, state.paid_after)[: limit + 1]
        page = interleave(f, p, state, limit)
        seen.extend(page.rows)
        if page.next_state is None:
            return seen
        # 커서 왕복도 거친다.
        state = MixState.from_cursor(page.next_state.to_cursor())
    raise AssertionError("끝나지 않는다")


def _gaps(rows: list[Row]) -> list[int]:
    """유료 편 앞마다 연달아 나온 무료 편 수."""
    gaps, run = [], 0
    for r in rows:
        if r.paid:
            gaps.append(run)
            run = 0
        else:
            run += 1
    return gaps


def test_paid_items_come_after_three_or_four_free_items():
    free, paid = _streams(40, 5)
    rows = _page_through(free, paid, seed=7, limit=100)
    gaps = _gaps(rows)
    assert len(gaps) == 5
    assert all(GAP_MIN <= g <= GAP_MAX for g in gaps), gaps
    assert not rows[0].paid, "첫 편부터 유료면 자물쇠가 먼저 보인다"


def test_never_two_paid_in_a_row_while_free_items_remain():
    free, paid = _streams(30, 10)
    rows = _page_through(free, paid, seed=1, limit=100)
    for a, b in zip(rows, rows[1:]):
        if a.paid and b.paid:
            # 무료가 바닥난 뒤에만 유료가 붙어 나온다.
            assert all(r.paid for r in rows[rows.index(a):])


def test_leftover_paid_go_to_the_end_when_free_runs_out():
    free, paid = _streams(5, 4)
    rows = _page_through(free, paid, seed=3, limit=100)
    assert len(rows) == 9
    assert [r.paid for r in rows[-2:]] == [True, True]


def test_each_stream_keeps_its_own_order():
    free, paid = _streams(20, 5)
    rows = _page_through(free, paid, seed=11, limit=100)
    assert [r.id for r in rows if not r.paid] == [r.id for r in free]
    assert [r.id for r in rows if r.paid] == [r.id for r in paid]


def test_paging_is_the_same_as_one_big_page():
    """장 크기와 무관하게 같은 배치 — 빠지거나 겹치는 편이 없다."""
    free, paid = _streams(37, 9)
    whole = [r.id for r in _page_through(free, paid, seed=42, limit=100)]
    for limit in (1, 2, 3, 5, 7, 12):
        paged = [r.id for r in _page_through(free, paid, seed=42, limit=limit)]
        assert paged == whole, f"limit={limit}"
    assert len(whole) == len(set(whole)) == 46


def test_no_paid_means_plain_free_order():
    free, _ = _streams(6, 0)
    rows = _page_through(free, [], seed=5, limit=4)
    assert [r.id for r in rows] == [r.id for r in free]


def test_gap_is_deterministic_and_within_range():
    for k in range(50):
        assert paid_gap(99, k) == paid_gap(99, k)
        assert GAP_MIN <= paid_gap(99, k) <= GAP_MAX
    # 3 과 4 가 둘 다 나온다 — 늘 같은 간격이면 기계적으로 보인다.
    assert {paid_gap(99, k) for k in range(50)} == {3, 4}


def test_seed_changes_by_member_and_kst_day():
    morning = datetime(2026, 10, 10, 1, 0, tzinfo=timezone.utc)  # KST 10:00
    evening = datetime(2026, 10, 10, 14, 0, tzinfo=timezone.utc)  # KST 23:00
    next_day = datetime(2026, 10, 10, 15, 30, tzinfo=timezone.utc)  # KST 다음날 00:30
    assert mix_seed(1, morning) == mix_seed(1, evening)
    assert mix_seed(1, morning) != mix_seed(1, next_day)
    assert mix_seed(1, morning) != mix_seed(2, morning)
    assert mix_seed(None, morning) == mix_seed(0, morning)


def test_cursor_round_trip_and_mark():
    state = MixState(seed=5, free_after=(0, 10), paid_after=None, since_paid=2, paid_count=1)
    cursor = state.to_cursor()
    assert is_mix_cursor(cursor)
    assert not is_mix_cursor({"sort_order": 0, "id": 3})
    assert not is_mix_cursor(None)
    assert MixState.from_cursor(cursor) == state
