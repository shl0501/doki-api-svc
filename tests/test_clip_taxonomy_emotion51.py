"""감정 51편 세트의 이름이 자동 감정 선택 후보로 읽히는지.

새 세트는 `{감정}_{시작표정}[_2|_3|_strong]` 으로 구워진다. 분류가 이 이름을 못 읽으면
"특별 행동"으로 떨어져 통화 중 자동으로 절대 안 나오고 행동 버튼에 뜬다.
"""

import pytest

from app.services.character import clip_taxonomy
from app.services.character.clip_picker import _failure_fallback

#: image-pipeline motion_clips/emotion_definition.json 의 51편(2026-10-04).
EMOTION51 = [
    "glad_good", "glad_good_2", "amused_good", "amused_good_2", "amused_good_strong", "amused_bad",
    "joy_good", "admiring_good", "relieved_good", "relieved_bad", "grateful_good", "grateful_bad",
    "tender_good", "encouraging_good", "sympathy_good", "sympathy_bad", "worried_good", "worried_bad",
    "curious_good", "curious_good_2", "curious_good_3", "surprised_good", "surprised_good_strong",
    "surprised_bad", "shy_good", "shy_good_2", "shy_bad", "flutter_good", "affection_good",
    "affection_good_2", "wistful_good", "wistful_good_2", "playful_good", "pouty_good", "pouty_bad",
    "sheepish_good", "sorry_good", "sorry_bad", "wary_good", "wary_bad", "displeased_good",
    "angry_bad", "dumbfounded_good", "dumbfounded_bad", "hurt_good", "hurt_bad", "sad_good",
    "sad_good_strong", "sad_bad",
]


def test_all_49_emotion_clips_are_auto_pick_candidates_with_a_description():
    assert len(EMOTION51) == 49  # idle 2 편을 뺀 감정 영상
    for key in EMOTION51:
        assert clip_taxonomy.mode(key) == "emotion", key
        assert clip_taxonomy.use_when(key), key
        assert clip_taxonomy.mode(f"s3__{key}") == "emotion", key


@pytest.mark.parametrize("key, base", [
    ("glad_good_2", "glad"),
    ("curious_good_3", "curious"),
    ("amused_good_strong", "amused_strong"),
    ("s2__surprised_good_strong", "surprised_strong"),
    ("sorry_bad", "sorry"),
    # 8월 세트의 이름은 예전과 같게 읽힌다
    ("angry_good", "angry"),
    ("surprise_good", "surprise"),
    ("smile_soft", "smile_soft"),
    ("finger_heart_good", "finger_heart"),
])
def test_base_key(key, base):
    assert clip_taxonomy.base_key(key) == base


def test_strong_version_reads_differently_from_the_base():
    assert clip_taxonomy.use_when("amused_good_strong") != clip_taxonomy.use_when("amused_good")
    assert clip_taxonomy.use_when("sad_good_strong") != clip_taxonomy.use_when("sad_good")
    # 변형은 같은 감정이다
    assert clip_taxonomy.use_when("glad_good_2") == clip_taxonomy.use_when("glad_good")


def test_idle_and_speaking_stay_structural():
    for key in ("idle_good", "idle_bad", "s3__idle_good", "speak_good"):
        assert clip_taxonomy.mode(key) == "structural"


def test_outage_fallback_finds_new_set_clips():
    # 클립 선택 모델이 죽었을 때도 새 세트만 있는 단계에서 강한 감정은 잡혀야 한다.
    pool = [{"clip_key": k} for k in EMOTION51]
    assert _failure_fallback(pool, "캐릭터가 방금 한 말: 진짜 짜증나")["clip_key"] == "angry_bad"
    assert _failure_fallback(pool, "캐릭터가 방금 한 말: 너무 서운해")["clip_key"] == "sad_good"
    assert _failure_fallback(pool, "캐릭터가 방금 한 말: 합격 축하해!")["clip_key"] == "joy_good"
    assert _failure_fallback(pool, "캐릭터가 방금 한 말: 미안해요")["clip_key"] == "sorry_good"
