"""특별행동의 탭(분류)은 서버가 정한다.

예전에는 앱이 영상 이름(clip_key)을 보고 탭을 골랐다. 그러면 새 행동 영상이 생길 때마다 앱을
다시 내야 했다(iOS `CallActionCategory.resolve`, Android `CallActionCategory`, 웹
`callActionCategory.ts` 가 같은 표를 따로 들고 있었다). 이제 서버가 언제나 분류를 채워 보내고,
탭 이름·순서는 `app_config` 의 `action.categories` 에서 온다.

분류 id 는 DB 값 그대로다(aegyo·touch·allure·private). 화면에 보이는 낱말과 따로 간다 —
App Store 반려로 낱말을 바꾼 적이 있지만 id 는 그대로였다.
"""

from __future__ import annotations

DEFAULT_CATEGORY = "aegyo"
#: 수위가 가장 높은 묶음("스페셜" 탭). 앱에는 보내지 않는다(`content_access.hidden_from_client`).
PRIVATE_ACTION_CATEGORY = "private"

#: 예전 이름·별칭 → 지금 id. 운영자가 다른 낱말로 적어 넣어도 탭을 잃지 않게.
_ALIASES = {
    "aegyo": "aegyo",
    "cute": "aegyo",
    "touch": "touch",
    "interaction": "touch",
    "interactive": "touch",
    "allure": "allure",
    "sexy": "allure",
    "flirt": "allure",
    "seductive": "allure",
    "private": "private",
    "mature": "private",
}

#: 분류가 비어 있는 옛 클립을 위한 마지막 수단. 새 클립은 `action_category` 를 적는다.
_TOUCH_KEYS = frozenset({"cheek_cup", "cheek_poke", "cheek_squish", "double_cheek_poke"})
_ALLURE_KEYS = frozenset(
    {
        "groove_sway",
        "hair_flip",
        "hip_pop_pose",
        "hip_sway",
        "lip_touch_gaze",
        "over_shoulder_look",
        "shoulder_tease",
    }
)


def resolve_action_category(category: str | None, clip_key: str | None = None) -> str:
    """DB 에 적힌 분류를 정규화한다. 비어 있으면 영상 이름으로, 그래도 모르면 애교."""
    if category:
        known = _ALIASES.get(category.strip().lower())
        if known:
            return known
        # 운영자가 새 탭 id 를 만들었으면 그대로 보낸다 — 탭 정의(`action.categories`)에
        # 있으면 앱이 새 탭으로, 없으면 첫 탭으로 넣는다.
        return category.strip().lower()
    if clip_key in _TOUCH_KEYS:
        return "touch"
    if clip_key in _ALLURE_KEYS:
        return "allure"
    return DEFAULT_CATEGORY


#: DB 체크 제약(`ck_character_action/clip_action_category`)이 받는 값. 탭 id `allure` 는 예전 저장값 `sexy` 로 적는다.
_STORAGE = {"aegyo": "aegyo", "touch": "touch", "allure": "sexy", "private": "private"}


def storage_action_category(category: str) -> str:
    """운영자가 적은 분류(탭 id·별칭)를 DB 에 넣을 값으로 바꾼다.

    탭 id 는 `allure` 인데 DB 제약은 `sexy` 만 받아서, 관리 화면에서 `allure` 로 저장하면 제약 위반으로
    실패했다. 읽을 때는 [resolve_action_category] 가 `sexy` 를 다시 `allure` 로 돌린다.
    모르는 값은 정규화만 해서 그대로 둔다(제약이 거르면 그대로 오류가 난다).
    """
    normalized = category.strip().lower()
    return _STORAGE.get(_ALIASES.get(normalized, normalized), normalized)
