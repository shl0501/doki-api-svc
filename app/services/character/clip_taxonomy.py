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

    # ── 감정 51편 세트(2026-10-04 정의, image-pipeline docs/emotion-video-set.md) ──
    # 이름은 `{감정}_{시작표정}[_2|_3|_strong]`. 변형(_2·_3)은 같은 감정의 다른 영상이라
    # 같은 문구를 쓰고, 강한 버전(_strong)은 세기가 달라 뜻이 갈리므로 따로 둔다.
    # shy·surprised·sad·worried·sorry·angry 는 위의 8월 문구를 그대로 쓴다.
    "glad":          "상대가 나타난 것 자체가 반가울 때 — 통화 연결·첫인사·오랜만의 재회. 좋은 소식 때문이면 joy",
    "amused":        "상대의 농담·엉뚱한 말·귀여운 실수가 가볍게 웃길 때(피식). 크게 웃길 때는 amused_strong",
    "amused_strong": "정말 웃겨서 빵 터졌을 때. 가벼운 농담에 쓰면 과하다",
    "joy":           "좋은 소식·기다리던 일이 이뤄져 들뜰 때. 상대를 만난 것 자체면 glad",
    "admiring":      "상대가 해낸 일·자랑·새로운 모습이 대단해 감탄할 때",
    "relieved":      "걱정하던 일이 괜찮다고 확인됐을 때 — '괜찮아'·오해가 풀림·혼날 줄 알았는데 넘어감",
    "grateful":      "상대가 챙겨 주거나 배려·위로해 줘서 고마울 때",
    "tender":        "눈치를 보거나 미안해하는 상대를 다정하게 챙겨 줄 때 — 괜찮다는 듯",
    "encouraging":   "움츠러들거나 도전을 앞둔 상대를 북돋을 때 — '할 수 있어'",
    "sympathy":      "상대가 이미 겪은 고생·안 좋은 일이 안쓰러울 때. 앞으로 생길 일이 걱정이면 worried",
    "curious":       "흥미로운 얘기가 시작되거나 상대가 속내를 꺼내 더 듣고 싶을 때",
    "surprised_strong": "무거운 소식·충격적인 말에 굳었을 때. 가벼운 놀람이면 surprised",
    "flutter":       "고백·직접적인 애정 표현·뜻밖의 다정함에 가슴이 뛸 때",
    "affection":     "특별한 일이 없어도 상대가 소중하게 느껴질 때 — 상대가 자기 얘기를 하거나 애쓰는 게 보일 때",
    "wistful":       "통화가 끝나거나 만날 수 없어 아쉬울 때 · '보고 싶었어'",
    "playful":       "놀릴 거리가 생겼거나 상대가 먼저 장난을 걸어 짓궂게 받아칠 때",
    "pouty":         "놀림·늦은 답·편을 안 들어 줘서 삐졌을 때 — 화난 게 아니라 달래 주길 바란다",
    "sheepish":      "내 실수나 속마음이 드러나 멋쩍을 때 · 모르는 걸 들켰을 때",
    "wary":          "선을 넘는 접근·개인정보 캐묻기·추궁에 경계할 때",
    "displeased":    "뻔한 말·건성인 답·선에 닿은 농담이 못마땅해 정색할 때. 아직 화는 아니다",
    "dumbfounded":   "뻔뻔하거나 앞뒤가 안 맞는 말에 어이없을 때 · 썰렁한 농담에 헛웃음",
    "hurt":          "연락이 없었거나 비교당했거나 마음을 몰라줘서 서운할 때",
    "sad_strong":    "상실·이별처럼 정말 슬픈 얘기에 울컥할 때. 가벼운 서운함·아쉬움에 쓰면 무겁다",
}

#: 재생 구조의 부품. 감정도 행동도 아니다.
_STRUCTURAL = re.compile(r"^(idle|speak)|_talking$")
#: 단계 접두(s2__, s3__). 분류는 접두를 뗀 이름으로 본다.
_STAGE_PREFIX = re.compile(r"^s\d+__")


_VARIANT = re.compile(r"^(?P<base>.+)_(?:good|bad)(?P<tail>_\d+|_strong)?$")


def base_key(clip_key: str) -> str:
    """단계 접두(s2__)·진입상태 접미(_good/_bad)·변형 번호(_2·_3)를 뗀 이름.

    서지안 2단계부터는 클립이 {감정}_{진입상태} 로 구워진다(이하은2 설계).
    angry_good 과 angry 는 같은 감정이므로 분류는 접미를 떼고 본다.
    감정 51편 세트는 같은 감정의 다른 영상에 _2·_3 을, 강한 버전에 _strong 을 붙인다.
    변형은 같은 감정이고(glad_good_2 → glad), 강한 버전은 세기가 달라 뜻이 갈리므로
    `_strong` 을 남긴다(amused_good_strong → amused_strong).
    idle·speak 계열은 structural 판정이 먼저라 여기 영향이 없다.
    """
    key = _STAGE_PREFIX.sub("", clip_key or "")
    matched = _VARIANT.match(key)
    if not matched:
        return key
    return matched["base"] + ("_strong" if matched["tail"] == "_strong" else "")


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


def clip_mode(clip_key: str, pick_role: str | None) -> str:
    """클립 행이 정한 역할이 있으면 그것, 없으면 이름으로 판정한다. 구조 부품은 늘 structural."""
    if mode(clip_key) == "structural":
        return "structural"
    return pick_role or mode(clip_key)


def clip_use_when(clip_key: str, own: str | None) -> str | None:
    """클립 행의 문구가 있으면 그것, 없으면 공용 문구. 세트·캐릭터마다 다른 문구가 여기서 이긴다."""
    return (own or "").strip() or use_when(clip_key)
