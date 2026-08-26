"""클립 분류의 정본 — 감정 선택용인가, 특별 지정 행동인가.

모든 캐릭터의 클립은 셋 중 하나다.

    emotion     대화 중 캐릭터의 발화에 맞춰 **자동으로** 골라 트는 감정 표현.
                `USE_WHEN` 의 문구가 곧 LLM 선택 프롬프트의 재료다.
    special     자동 선택에는 절대 넣지 않는 지정 행동(애교·포즈 계열).
                통화 화면의 행동 시트에서 사용자가 직접 눌러 튼다.
    structural  idle·speaking 계열. 재생 구조의 부품이라 어느 쪽도 아니다.

분류를 DB 컬럼이 아니라 코드에 두는 이유: 같은 clip_key 는 캐릭터가 달라도
같은 동작이다(파이프라인이 같은 이름으로 굽는다). 여기 한 줄이 전 캐릭터에
적용되고, 목록에 없는 새 키는 **special 로 떨어진다** — 자동 선택은 검증된
목록만 쓰는 게 안전하다.
"""

from __future__ import annotations

import re

#: 감정 선택 후보. 값은 "이럴 때 쓴다" — LLM 에게 그대로 보여 주는 문구다.
USE_WHEN: dict[str, str] = {
    # 웃음 — 세기순
    "smile":         "기분 좋게 수긍하거나 화해할 때. 그냥 평범한 말이면 none 이 맞다",
    "giggle":        "가볍게 재밌을 때 · 웃긴 얘기를 들었을 때 · 놀림을 웃어넘길 때",
    # 오답을 독점하던 항목이다. 평가 두 번에서 나쁜 선택 11건 중 10건이 이거였다 —
    # "장난치지 말고 말해봐요", "저 진짜 화 안 났는데" 처럼 **상대의 장난을 지적하거나
    # 해명하는** 말에 붙었다. 캐릭터 자신이 능청을 떠는 경우로 좁힌다.
    "flirty_laugh":  (
        "캐릭터 본인이 먼저 능청을 떨거나 짓궂게 흘릴 때 — 알면서 모른 척, 여지 주기. "
        "상대의 장난을 지적하거나(장난치지 마요) 오해를 해명할 때(화 안 났어요)는 아니다"
    ),
    "happy":         "크게 기쁠 때 · 좋은 소식 · 들떠 있을 때",
    "big_laugh":     "빵 터졌을 때 — 박장대소",
    "soft_smile":    "기분이 풀리며 은은하게 웃을 때",
    # 인정·동의
    "clap":          "상대가 뭔가 해냈을 때 환호하며 축하",
    "thumbs_up":     "잘했다고 짧게 인정할 때",
    "ok_sign":       "동의·수락 · 약속이 정해졌을 때",
    "chef_kiss":     "최고라고 감탄할 때",
    # 감동·애정
    "touched":       "마음이 뭉클할 때 · 고마울 때",
    "embarrassed":   "칭찬이나 고백을 듣고 수줍을 때",
    "shy":           "칭찬받아 부끄러울 때",
    "finger_heart":  "사랑한다고 표현할 때 — 손가락 하트",
    "big_heart_arms": "사랑한다고 크게 표현할 때 — 머리 위 하트",
    "wink":          "플러팅 · 장난스럽게 눈짓할 때",
    # 놀람·의문
    "surprised":     "예상 못 한 말에 놀랐을 때 — 좋은 쪽이든 나쁜 쪽이든",
    "surprise_good": "좋은 소식에 깜짝 놀랐을 때",
    "head_tilt":     "말을 못 알아들어 갸웃할 때",
    "thinking":      "뭐라고 답할지 고민할 때",
    # 부정 — 세기순
    "head_shake":    "아니라고 부인 · 가볍게 거절 · 안타까울 때",
    "pouting":       "삐졌을 때 · 놀림이 서운할 때",
    "sulky":         "삐졌을 때 · 놀림이 서운할 때",
    "sad":           "슬픈 이야기에 공감 · 서운함 · 나쁜 소식에 가라앉을 때",
    "stern":         "기분이 상해 정색할 때",
    "fear":          "무섭거나 위협적인 말에 움츠러들 때",
    "angry":         "무례한 말에 화가 났을 때",
    # 미안·머쓱
    "scratch_head":  "머쓱할 때 · 가벼운 실수 · 겸연쩍은 칭찬",
    "apology":       "진지하게 사과할 때",
    "sorry":         "미안할 때",
    # 응원·의사표시
    "cheer":         "도전을 앞둔 상대를 응원할 때",
    "fighting_pose": "기운 내라고 파이팅을 외칠 때",
    "head_pat":      "잘했다고 쓰다듬어 주거나 위로할 때",
    "shrug":         "모르겠다 · 어쩔 수 없다고 으쓱할 때",
    "shush":         "비밀이라고 쉿 할 때",
    "stop_palm":     "그만하라고 장난스럽게 막을 때",
    "cross_arms_x":  "절대 안 된다고 강하게 거부할 때",
    "finger_wag":    "안 되지~ 하고 장난스럽게 금지할 때",
    "puppy_eyes":    "부탁하며 조를 때",
    "peace_pose":    "신나서 브이를 그릴 때",
    # 이서연·유이·박세라 세트에만 있는 감정들
    "laugh":         "참지 못하고 크게 웃음이 터졌을 때 — 박장대소",
    "sigh":          "답답하거나 지쳐서 한숨이 나올 때",
    "disappointed":  "실망했을 때 · 기대가 어긋났을 때",
    "disgust":       "불쾌한 이야기에 질색할 때",
    # 서지안 2단계 신규 — 로드맵 구멍을 채운 것들
    "cheer_up":      "힘든 상대를 다독이며 응원할 때",
    "cold_hot":      "춥거나 덥다는 얘기가 나왔을 때",
    "cute_jealousy": "다른 사람 얘기에 귀엽게 질투할 때",
    "greet_wave":    "밝게 손 흔들어 인사할 때",
    "heart_struck":  "설레는 말에 심쿵했을 때",
    "hungry":        "밥·배고픔 얘기가 나왔을 때",
    "lean_in":       "흥미로워서 몸을 기울여 들을 때",
    "peek_glance":   "눈치를 보며 곁눈질할 때",
    "pity":          "안타까운 이야기에 어떡해 할 때",
    "reunion":       "오랜만에 다시 만나 반가울 때",
    "sick":          "아프다는 얘기가 나왔을 때",
    "stretch":       "나른하게 기지개를 켤 때 — 막 일어남",
    "worried":       "상대가 걱정될 때",
    "smile_soft":    "옅게 미소 지을 때",
    # 인사·상태
    "bow":           "격식 있게 인사할 때 · 정중한 감사",
    "wave":          "가볍게 손 흔들어 인사할 때 — 시작·끝·재회",
    "yawn":          "졸리거나 대화가 늘어질 때",
}

#: 재생 구조의 부품. 감정도 행동도 아니다.
_STRUCTURAL = re.compile(r"^(idle|speak)|_talking$")
#: 단계 접두(s2__, s3__). 분류는 접두를 뗀 이름으로 본다.
_STAGE_PREFIX = re.compile(r"^s\d+__")


def base_key(clip_key: str) -> str:
    """단계 접두(s2__)와 진입상태 접미(_good/_bad)를 뗀 이름.

    서지안 2단계부터는 클립이 {감정}_{진입상태} 로 구워진다(이하은2 설계).
    angry_good 과 angry 는 같은 감정이므로 분류는 접미를 떼고 본다.
    idle·speak 계열은 structural 판정이 먼저라 여기 영향이 없다.
    """
    key = _STAGE_PREFIX.sub("", clip_key or "")
    for suffix in ("_good", "_bad"):
        if key.endswith(suffix):
            return key[: -len(suffix)]
    return key


def mode(clip_key: str) -> str:
    """'emotion' | 'special' | 'structural'. 모르는 키는 special 이다."""
    raw = _STAGE_PREFIX.sub("", clip_key or "")
    if _STRUCTURAL.search(raw):
        return "structural"
    key = base_key(clip_key)
    if key in USE_WHEN:
        return "emotion"
    return "special"


def use_when(clip_key: str) -> str | None:
    return USE_WHEN.get(base_key(clip_key))
