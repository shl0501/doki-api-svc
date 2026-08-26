"""순위·점수 기반 선택 규칙.

모델이 상위 3개를 점수와 함께 주면, 무엇을 쓸지는 규칙이 정한다 —
1위가 압도적이면 반복이어도 1위, 아니면 최근에 쓴 것을 건너뛴다.
"""

from app.services.character import clip_picker as cp


def setup_function():
    cp.forget(1, 7)


# ── 규칙 자체 ────────────────────────────────────────────────────────

def test_dominant_wins_even_if_repeated():
    r = [("giggle", 92), ("smile", 60), ("happy", 55)]
    assert cp._apply_rules(r, recent=["giggle", "giggle"]) == "giggle"


def test_close_scores_skip_the_recent_one():
    r = [("giggle", 70), ("smile", 62), ("happy", 55)]
    assert cp._apply_rules(r, recent=["giggle"]) == "smile"
    assert cp._apply_rules(r, recent=["giggle", "smile"]) == "happy"


def test_all_recent_falls_back_to_speaking():
    r = [("giggle", 70), ("smile", 62), ("happy", 55)]
    assert cp._apply_rules(r, recent=["giggle", "smile", "happy"]) == "none"


def test_hard_ban_beats_dominance():
    """연속 상한은 압도적 점수로도 못 넘는다 — 네 번째 반복은 어떤 근거로도 안 된다."""
    r = [("giggle", 99), ("smile", 10), ("happy", 5)]
    assert cp._apply_rules(r, banned=["giggle"]) == "smile"


def test_model_saying_none_stays_none():
    assert cp._apply_rules([("none", 0)]) == "none"


def test_single_candidate_is_dominant_by_definition():
    assert cp._apply_rules([("giggle", 40)], recent=["giggle"]) == "giggle"


# ── 이력 ────────────────────────────────────────────────────────────

def test_recent_window_holds_two():
    for k in ("a", "b", "c"):
        cp.note_pick(1, 7, k)
    assert cp.recent_picks(1, 7) == ["c", "b"]


def test_hard_ban_after_three_in_a_row():
    assert cp.repeat_banned(1, 7) == []
    for _ in range(3):
        cp.note_pick(1, 7, "giggle")
    assert cp.repeat_banned(1, 7) == ["giggle"]
    cp.note_pick(1, 7, "smile")
    assert cp.repeat_banned(1, 7) == []


def test_speaking_turn_clears_history():
    for _ in range(3):
        cp.note_pick(1, 7, "giggle")
    cp.note_pick(1, 7, None)
    assert cp.repeat_banned(1, 7) == []
    assert cp.recent_picks(1, 7) == []


def test_history_is_per_member_and_character():
    for _ in range(3):
        cp.note_pick(1, 7, "giggle")
    assert cp.repeat_banned(2, 7) == []
    assert cp.repeat_banned(1, 8) == []
    cp.forget(1, 7)


def test_new_call_forgets():
    for _ in range(3):
        cp.note_pick(1, 7, "giggle")
    cp.forget(1, 7)
    assert cp.repeat_banned(1, 7) == []
