"""DB 로 관리하는 운영 설정(`app_config`).

배포 없이 바꿔야 하는 제품 정책이 여기 산다 — 게스트 한도, 가격, 노출 목록 같은 것.
환경마다 달라지는 값(주소·타임아웃)은 `app.config.Settings` 가 갖는다.

**값의 출처는 DB 하나다.** 키마다 타입과 허용 범위는 여기 선언하지만 기본값은 두지
않는다. 행이 없으면 코드가 조용히 어떤 값을 지어내는 대신 실패한다 — 정책 값이
코드와 DB 두 곳에 있으면 어느 쪽이 맞는지 알 수 없게 된다. 행은 마이그레이션이 넣는다.

읽는 길은 둘이다.

- `get`: 프로세스 메모리에 잠깐 담아 둔 값을 준다. 요청마다 읽는 정책에 쓴다.
- `read_in_transaction`: 담아 둔 값을 거치지 않고 지금 트랜잭션에서 읽는다. 돈이
  움직이는 자리(가격·만료일)는 이쪽을 쓴다 — 값이 바뀐 직후의 결제가 옛 값으로
  처리되면 안 된다.
"""

from __future__ import annotations

import json

import logging
import time
from dataclasses import dataclass
from typing import Callable, Generic, TypeVar

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import InternalFailure, Unprocessable
from app.models.system.app_config import AppConfig

logger = logging.getLogger(__name__)

T = TypeVar("T")

#: 담아 둔 값을 믿는 시간(초). 운영자가 행을 고치면 이 안에 모든 프로세스에 반영된다.
CACHE_TTL_SECONDS = 30.0


class AppSettingError(InternalFailure, RuntimeError):
    """정책 행이 없거나 값이 틀리다. 잡지 않으면 500 `APP_SETTING_UNAVAILABLE`."""

    code = "APP_SETTING_UNAVAILABLE"
    default_message = "서버 설정을 읽지 못했습니다."

    def __init__(self, key: str, message: str) -> None:
        super().__init__()
        self.key = key
        self.args = (f"app_config[{key}]: {message}",)

    def __str__(self) -> str:
        return self.args[0]


class AppSettingMissing(AppSettingError):
    """행이 없다. 마이그레이션이 돌지 않았거나 누가 행을 지웠다."""


class AppSettingInvalid(AppSettingError):
    """행은 있는데 값이 선언한 타입·범위를 벗어난다."""


class AppSettingValueRejected(Unprocessable):
    """관리자가 넣으려는 값이 그 키의 타입·범위에 맞지 않는다. 422 `{code, message}`."""

    code = "INVALID_VALUE"
    detail_form = "object"


def check_admin_value(key: str, raw: str) -> "AppSetting | None":
    """관리자가 `key` 에 `raw` 를 넣어도 되는지 본다. 서버가 타입을 아는 키면 그 선언을 돌려주고,
    값이 틀리면 `AppSettingValueRejected` 를 던진다. 모르는 키는 None(검사하지 않는다)."""
    known = {s.key: s for s in ALL_SETTINGS}.get(key)
    if known is not None:
        try:
            known.parse(raw)
        except ValueError as exc:
            raise AppSettingValueRejected(f"{key}: {exc}") from exc
    return known


@dataclass(frozen=True)
class AppSetting(Generic[T]):
    key: str
    parse: Callable[[str], T]
    #: `GET /api/v1/app/config` 로 앱에 내려가도 되는 값인가.
    is_public: bool
    description: str


def _integer(*, minimum: int) -> Callable[[str], int]:
    def parse(raw: str) -> int:
        value = int(raw.strip())
        if value < minimum:
            raise ValueError(f"must be at least {minimum}")
        return value

    return parse


def _flag(raw: str) -> bool:
    """`true` 또는 `false`. 다른 글자는 받지 않는다 — 오타가 조용히 꺼짐이 되면 안 된다."""
    value = raw.strip().lower()
    if value not in ("true", "false"):
        raise ValueError("must be true or false")
    return value == "true"


def _id_set(raw: str) -> frozenset[int]:
    """쉼표로 구분한 양의 정수 id. 빈 문자열은 빈 집합이다."""
    parts = [part.strip() for part in raw.split(",") if part.strip()]
    values = frozenset(int(part) for part in parts)
    if any(value <= 0 for value in values):
        raise ValueError("ids must be positive")
    return values


SPECIAL_CLIP_PRICE = AppSetting(
    "price.call_action_cost",
    _integer(minimum=1),
    is_public=True,
    description="특별행동 영상 한 편의 크레딧 가격",
)
GUEST_CALL_LIMIT = AppSetting(
    "guest.call_limit",
    _integer(minimum=0),
    is_public=True,
    description="게스트가 가입 없이 걸 수 있는 통화 수. 서버가 센다",
)
GUEST_SHORTS_LIMIT = AppSetting(
    "guest.shorts_limit",
    _integer(minimum=0),
    is_public=True,
    description="게스트가 볼 수 있는 쇼츠 수. 앱이 센다(서버는 목록을 자르지 않는다)",
)
STAGE_MIN_CLIPS = AppSetting(
    "stage.min_clips",
    _integer(minimum=1),
    is_public=False,
    description="라이브 클립이 이 편수 미만인 단계는 통화할 수 없는 것으로 본다",
)
PHOTO_COOLDOWN_TURNS = AppSetting(
    "photo.cooldown_turns",
    _integer(minimum=0),
    is_public=False,
    description="직전 사진 이후 이만큼의 텍스트 턴이 쌓여야 다음 사진을 보낸다. 0 이면 매 턴",
)
HIDDEN_CHARACTER_IDS = AppSetting(
    "character.hidden_ids",
    _id_set,
    is_public=False,
    description="목록·탐색·검색에서 감출 캐릭터 id(쉼표 구분). 상세 조회와 통화는 막지 않는다",
)
CREDIT_BONUS_EXPIRE_DAYS = AppSetting(
    "credit.bonus_expire_days",
    _integer(minimum=0),
    is_public=False,
    description="충전 보너스 크레딧의 유효기간(일). 0 이면 무기한",
)
CREDIT_PAID_EXPIRE_MONTHS = AppSetting(
    "credit.paid_expire_months",
    _integer(minimum=0),
    is_public=True,
    description="결제로 충전한 유상 크레딧의 유효기간(개월). 결제 시점부터 센다. 0 이면 무기한",
)
PAYMENT_SELF_CANCEL_DAYS = AppSetting(
    "payment.self_cancel_days",
    _integer(minimum=1),
    is_public=True,
    description="결제 승인 뒤 회원이 직접 취소할 수 있는 기간(일)",
)
PREREGISTER_OFFER_ENABLED = AppSetting(
    "promo.preregister.enabled",
    _flag,
    is_public=True,
    description="앱 사전신청 창과 그 창의 특가 상품을 연다. false 면 창도 결제도 닫힌다",
)
PREREGISTER_BONUS_CREDITS = AppSetting(
    "promo.preregister.bonus_credits",
    _integer(minimum=0),
    is_public=True,
    description="휴대폰 번호로 사전신청하고 그 번호로 본인인증한 회원에게 주는 무료 크레딧. 0 이면 주지 않는다",
)

# ---- 통화 크레딧·가입 보너스·private 특별행동 가격(2026-10-21, 마이그레이션 147).
# 앞의 넷은 행이 없거나 값이 틀리면 0(꺼짐)으로 읽는다(`services.credit.call_billing`) — 계약이
# "서버 기본값은 0" 이다. 0 은 받지 않거나 주지 않는 쪽이라 돈을 잃는 실패가 아니다.
CALL_CREDIT_COST = AppSetting(
    "price.call_credit_cost",
    _integer(minimum=0),
    is_public=True,
    description="스테이지 도전(새 통화) 한 번의 크레딧 가격. 0 이면 받지 않는다",
)
CALL_RETRY_COST = AppSetting(
    "price.call_retry_cost",
    _integer(minimum=0),
    is_public=True,
    description="재도전 가격 표시용. 서버는 새 통화 시작을 price.call_credit_cost 로 받는다",
)
GIRLFRIEND_CALL_PER_MINUTE = AppSetting(
    "price.girlfriend_call_per_minute",
    _integer(minimum=0),
    is_public=True,
    description="여자친구 통화 1분의 크레딧 가격. 0 이면 받지 않는다",
)
SIGNUP_BONUS_CREDITS = AppSetting(
    "promo.signup_bonus_credits",
    _integer(minimum=0),
    is_public=True,
    description="소셜 가입으로 새 회원이 생길 때 주는 무상 크레딧. 0 이면 주지 않는다",
)
#: 채팅방(통화 밖 글 채팅) 메시지 한 개의 가격(2026-10-21, 마이그레이션 148). 행이 없거나 틀리면
#: 0(꺼짐)으로 읽는다(`services.credit.chat_billing`) — 통화 가격들과 같은 규칙이다.
CHAT_MESSAGE_COST = AppSetting(
    "price.chat_message_cost",
    _integer(minimum=0),
    is_public=True,
    description="채팅방(통화 밖 글 채팅)에서 보내는 메시지 한 개의 크레딧 가격. 0 이면 받지 않는다",
)
#: private 는 파는 값이라 0 을 받지 않는다. 행이 없으면 팔지 않는다(`price.call_action_cost` 와 같다).
PRIVATE_ACTION_COST = AppSetting(
    "price.private_action_cost",
    _integer(minimum=1),
    is_public=True,
    description="여자친구의 private 특별행동 한 편의 크레딧 가격",
)

#: App Store 1.1.4 때문에 iOS 에서 빼던 스페셜(private) 특별행동을 서버에서 다시 켠다. 성인 등급은
#: 이 스위치와 무관하게 iOS 에서 빠진다. 행이 없거나 틀리면 꺼짐으로 본다(`content_access`).
IOS_PRIVATE_ACTIONS_ENABLED = AppSetting(
    "ios.private_actions_enabled",
    _flag,
    is_public=True,
    description="iOS 에도 private(스페셜) 특별행동을 잠금·가격과 함께 보낸다. false 면 iOS 목록에서 뺀다",
)

#: 안드로이드를 성인 축에서 웹과 같게 다룬다(2026-10-21, 마이그레이션 149). 켜지면 성인 등급
#: 캐릭터·쇼츠·게시글·특별행동이 안드로이드 목록에 실리고, 본인인증 성인이 아니면 잠긴 채(원본 주소
#: 없이) 내려간다. 행이 없거나 틀리면 꺼짐(오늘 동작) — `content_access`. iOS 와 무관하다.
ANDROID_ADULT_CONTENT_ENABLED = AppSetting(
    "android.adult_content_enabled",
    _flag,
    is_public=True,
    description="안드로이드에 성인 등급 캐릭터·쇼츠·게시글을 웹처럼 잠금으로 싣고 본인인증 성인에게 연다. false 면 안드로이드에서 뺀다",
)
#: 안드로이드 목록·탐색·검색에 웹처럼 모든 캐릭터(켜지 않은 캐릭터·탐색 영상 없는 캐릭터)를 띄운다
#: (2026-10-21, 마이그레이션 149, 처음 값 true). `character.hidden_ids` 는 웹처럼 계속 뺀다.
#: 행이 없거나 틀리면 꺼짐 — `services.character.availability.client_lists_all_characters`.
ANDROID_ALL_CHARACTERS_ENABLED = AppSetting(
    "android.all_characters_enabled",
    _flag,
    is_public=True,
    description="안드로이드 목록·탐색에 웹처럼 켜지 않은 캐릭터와 탐색 영상 없는 캐릭터도 띄운다. false 면 켠 캐릭터만",
)
#: 안드로이드 앱의 본인인증 진입점(앱 안 KCP). iOS 는 `app.identity_verification` 을 계속 읽는다.
#: 서버는 이 값을 읽지 않는다 — 앱이 읽는 공개 스위치다(마이그레이션 149).
ANDROID_IDENTITY_VERIFICATION = AppSetting(
    "android.identity_verification",
    _flag,
    is_public=True,
    description="안드로이드 앱에 본인인증(앱 안 KCP) 진입점을 띄운다. iOS 는 app.identity_verification 을 읽는다",
)

def _attendance_rewards(raw: str) -> tuple[int, ...]:
    """7일 출석 보상표 — 양의 정수 일곱 개의 JSON 배열(예: [10,10,20,20,30,30,50])."""
    value = json.loads(raw)
    if not isinstance(value, list) or len(value) != 7:
        raise ValueError("must be a JSON array of seven rewards")
    if any(isinstance(n, bool) or not isinstance(n, int) or n < 1 for n in value):
        raise ValueError("rewards must be positive integers")
    return tuple(value)


# ---- 안드로이드 홈 탭(2026-10-29, 마이그레이션 158). 서버는 스위치를 읽지 않는다 — 앱이 읽는다.
ANDROID_HOME_ENABLED = AppSetting(
    "android.home_enabled",
    _flag,
    is_public=True,
    description="안드로이드 첫 탭을 홈(배너·캐릭터 소개)으로 바꾼다. false 면 지금처럼 탐색이 첫 탭",
)
HOME_NEW_CHARACTER_IDS = AppSetting(
    "home.new_character_ids",
    _id_set,
    is_public=False,
    description="홈 캐릭터 소개에서 NEW 딱지를 달 캐릭터 id(쉼표 구분). 비우면 딱지 없음",
)

# ---- 테스터 먼저 보기(2026-11-02, 마이그레이션 163). 공개 스위치가 꺼져 있어도 이 회원들에게는
# `GET /app/config` 가 그 스위치를 "true" 로 내준다(`TESTER_FLAGS`). 다 켜면 목록은 의미가 없다.
ANDROID_HOME_MEMBER_IDS = AppSetting(
    "android.home_member_ids",
    _id_set,
    is_public=False,
    description="android.home_enabled 가 꺼져 있어도 홈을 먼저 보여 줄 테스터 회원 id(쉼표 구분)",
)

# ---- 안드로이드 쇼츠 개편(2026-11-02, 마이그레이션 163). 앱이 읽는다.
ANDROID_SHORTS_V2_ENABLED = AppSetting(
    "android.shorts_v2_enabled",
    _flag,
    is_public=True,
    description="안드로이드 쇼츠 목록·재생 개편 화면을 연다. false 면 지금 쇼츠 화면",
)
ANDROID_SHORTS_V2_MEMBER_IDS = AppSetting(
    "android.shorts_v2_member_ids",
    _id_set,
    is_public=False,
    description="android.shorts_v2_enabled 가 꺼져 있어도 새 쇼츠 화면을 먼저 보여 줄 테스터 회원 id(쉼표 구분)",
)

# ---- 앱 쇼츠 피드 순서(2026-11-02, 마이그레이션 163). `services.shorts.feed_rank`.
SHORTS_FEED_UNSEEN_FIRST = AppSetting(
    "shorts.feed_unseen_first",
    _flag,
    is_public=False,
    description="앱 전체 쇼츠 피드를 안 본 편 먼저(캐릭터 번갈아·최신순), 본 편은 맨 아래로. false 면 최신순",
)

# ---- 홈 순위·오늘의 만남(2026-11-02, 마이그레이션 165). `services.character.ranking`·`routes.home`.
HOME_RANKING_ENABLED = AppSetting(
    "home.ranking_enabled",
    _flag,
    is_public=False,
    description="홈 캐릭터 목록 인기순에 이번 주 순위·변동을 싣는다. false 면 순위 없이 지금 순서",
)
HOME_DAILY_MEET_ENABLED = AppSetting(
    "home.daily_meet_enabled",
    _flag,
    is_public=False,
    description="홈 배너에 '오늘의 만남' 한 장을 끼운다(매일 한 명씩 돌아감). false 면 넣지 않음",
)
HOME_DAILY_MEET_IDS = AppSetting(
    "home.daily_meet_ids",
    _id_set,
    is_public=False,
    description="오늘의 만남으로 돌릴 캐릭터 id(쉼표 구분). 비우면 목록에 오르는 캐릭터 전부",
)

# ---- 화면 문구표(2026-11-02, 마이그레이션 166). 앱이 읽는다 — 서버는 모양만 본다.
UI_COPY_LANGUAGES = frozenset({"ko", "en", "ja", "hi", "es", "yue"})


def _ui_copy(raw: str) -> dict[str, dict[str, str]]:
    """{"<앱의 한국어 원문>": {"ko": "...", "en": "...", ...}}.

    열쇠는 앱 코드에 적힌 한국어 문구 그대로다. 앱은 화면 글자를 그릴 때 이 표에 그 원문이 있으면
    지금 언어의 값을 쓰고, 없으면 앱에 든 번역을 쓴다. 그래서 문구를 바꿔도 심사를 받지 않는다.
    """
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("must be a JSON object")
    for key, texts in value.items():
        if not isinstance(key, str) or not key.strip():
            raise ValueError("keys must be non-empty strings")
        if not isinstance(texts, dict) or not texts:
            raise ValueError(f"{key!r} must map languages to text")
        for language, text in texts.items():
            if language not in UI_COPY_LANGUAGES:
                raise ValueError(f"{key!r} has unknown language {language!r}")
            if not isinstance(text, str) or not text.strip():
                raise ValueError(f"{key!r} {language} must be non-empty text")
    return value


UI_COPY = AppSetting(
    "ui.copy",
    _ui_copy,
    is_public=True,
    description='화면 문구 덮어쓰기(JSON). {"<앱의 한국어 원문>": {"ko": "...", "en": "...", "ja": "...", "hi": "...", "es": "..."}}. 비면 앱 문구 그대로',
)


# ---- 앱에 박혀 있던 언어 목록·호감도 규칙(2026-11-03, 마이그레이션 177). 앱이 읽는다.
def _app_locales(raw: str) -> list[dict]:
    """[{"tag": "ko-KR", "label": "한국어", "content_locale": "ko", "device": ["ko"]}, ...].

    앱 언어 선택지에 **보여 줄** 언어다. 서버가 받는 언어(`SUPPORTED_UI_LOCALES`)와 따로 둔다 —
    새 언어는 서버가 먼저 받을 수 있게 하고, 콘텐츠·약관이 준비된 뒤 여기에 넣어 연다.
    `device` 는 폰 언어 규칙이다("zh-HK" 는 언어+지역, "yue" 는 언어만 본다). 첫 실행에 고른다.
    """
    from app.models.member.account_locale import content_locale_for
    from app.models.member.ui_locale import SUPPORTED_UI_LOCALES

    value = json.loads(raw)
    if not isinstance(value, list) or not value:
        raise ValueError("must be a non-empty JSON array")
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("every locale must be an object")
        tag = item.get("tag")
        if tag not in SUPPORTED_UI_LOCALES:
            raise ValueError(f"unsupported locale {tag!r}")
        if tag in seen:
            raise ValueError(f"duplicate locale {tag!r}")
        seen.add(tag)
        if not isinstance(item.get("label"), str) or not item["label"].strip():
            raise ValueError(f"{tag} needs a label")
        if item.get("content_locale") != content_locale_for(tag):
            raise ValueError(f"{tag} content_locale must be {content_locale_for(tag)!r}")
        device = item.get("device", [])
        if not isinstance(device, list) or not all(isinstance(d, str) and d.strip() for d in device):
            raise ValueError(f"{tag} device must be a list of locale patterns")
    return value


APP_LOCALES = AppSetting(
    "app.locales",
    _app_locales,
    is_public=True,
    description='앱 언어 선택지(JSON 배열, 이 순서). [{"tag","label","content_locale","device":[폰 언어 규칙]}]. SUPPORTED_UI_LOCALES 안의 언어만',
)

AFFINITY_HIDDEN_AFTER_TURNS = AppSetting(
    "game.affinity_hidden_after_turns",
    _integer(minimum=1),
    is_public=True,
    description="미션 통화에서 이 턴부터 호감도 게이지를 숨긴다(마지막 고백 전 긴장). game.call_turn_limit 와 같이 본다",
)


def _affinity_categories(raw: str) -> dict[str, dict[str, str]]:
    """{"INTEREST": {"ko": "관심", "en": "Interest", ...}, ...} — 통화 화면 호감도 변화의 항목 이름."""
    value = json.loads(raw)
    if not isinstance(value, dict) or not value:
        raise ValueError("must be a non-empty JSON object")
    for code, labels in value.items():
        if not isinstance(code, str) or not code.strip() or code != code.upper():
            raise ValueError("codes must be upper-case strings")
        if not isinstance(labels, dict) or not str(labels.get("ko", "")).strip():
            raise ValueError(f"{code} needs a ko label")
        for language, label in labels.items():
            if language not in UI_COPY_LANGUAGES:
                raise ValueError(f"{code} has unknown language {language!r}")
            if not isinstance(label, str) or not label.strip():
                raise ValueError(f"{code} {language} must be non-empty text")
    return value


AFFINITY_CATEGORIES = AppSetting(
    "game.affinity_categories",
    _affinity_categories,
    is_public=True,
    description='호감도 항목 이름(JSON). {"INTEREST": {"ko": "관심", "en": "Interest", ...}}. 없는 항목은 앱이 숫자만 보인다',
)

# ---- 안드로이드 쇼츠 바로 재생(2026-11-03, 마이그레이션 174). 앱이 읽는다.
ANDROID_SHORTS_PLAY_FIRST = AppSetting(
    "android.shorts_play_first_enabled",
    _flag,
    is_public=True,
    description="숏츠 탭을 누르면 바로 한 편을 재생하고 목록은 따로 연다. false 면 지금처럼 목록부터",
)
ANDROID_SHORTS_PLAY_FIRST_MEMBER_IDS = AppSetting(
    "android.shorts_play_first_member_ids",
    _id_set,
    is_public=False,
    description="android.shorts_play_first_enabled 가 꺼져 있어도 먼저 보여 줄 테스터 회원 id(쉼표 구분)",
)

#: 공개 스위치 → 그 스위치를 먼저 켜 줄 테스터 목록.
TESTER_FLAGS = {
    ANDROID_HOME_ENABLED.key: ANDROID_HOME_MEMBER_IDS,
    ANDROID_SHORTS_V2_ENABLED.key: ANDROID_SHORTS_V2_MEMBER_IDS,
    ANDROID_SHORTS_PLAY_FIRST.key: ANDROID_SHORTS_PLAY_FIRST_MEMBER_IDS,
}

# ---- MY 탭 출석 보상(2026-10-21, 마이그레이션 147). `services.credit.attendance`.
ATTENDANCE_ENABLED = AppSetting(
    "promo.attendance.enabled",
    _flag,
    is_public=True,
    description="MY 탭 출석 보상을 연다. false 면 카드를 숨기고 출석을 받지 않는다",
)
ATTENDANCE_REWARDS = AppSetting(
    "promo.attendance.rewards",
    _attendance_rewards,
    is_public=True,
    description="출석 1~7일차 무상 크레딧(JSON 배열 일곱 칸). 만료 없음",
)

# ---- 앱 안 피드백 보상(2026-10-23, 마이그레이션 151). `services.credit.feedback`.
# 스토어 리뷰가 아니라 앱 안 별점·의견에 한 번 준다(스토어 리뷰 보상은 정책 위반).
FEEDBACK_ENABLED = AppSetting(
    "promo.feedback.enabled",
    _flag,
    is_public=True,
    description="스테이지 클리어 뒤 앱 안 피드백(별점·한 줄 의견)을 묻고 보상한다. false 면 묻지 않는다",
)
FEEDBACK_REWARD = AppSetting(
    "promo.feedback.reward",
    _integer(minimum=0),
    is_public=True,
    description="앱 안 피드백을 처음 낸 회원에게 한 번 주는 무상 크레딧. 만료 없음. 0 이면 보상 없이 묻기만 한다",
)
# 닫은 회원에게 다시 묻는 간격과 횟수(2026-10-24, 마이그레이션 152).
FEEDBACK_RETRY_DAYS = AppSetting(
    "promo.feedback.retry_days",
    _integer(minimum=0),
    is_public=True,
    description="앱 안 피드백 창을 닫은 회원에게 다시 묻기까지 기다리는 날 수",
)
FEEDBACK_MAX_ASKS = AppSetting(
    "promo.feedback.max_asks",
    _integer(minimum=1),
    is_public=True,
    description="앱 안 피드백을 묻는 최대 횟수. 이만큼 닫으면 더 묻지 않는다",
)


def _version(raw: str) -> str:
    """점으로 구분한 숫자(예: 1.1, 1.0.12). "0" 은 막지 않는다는 뜻이다."""
    value = raw.strip()
    parts = value.split(".")
    if not parts or not all(part.isdigit() for part in parts):
        raise ValueError("must be dotted numbers like 1.0.12")
    return value


def _ordered_ids(raw: str) -> tuple[int, ...]:
    """쉼표로 구분한 양의 정수 id. **순서가 뜻이다**(앞에 세울 순서)."""
    values = tuple(int(part.strip()) for part in raw.split(",") if part.strip())
    if any(value <= 0 for value in values):
        raise ValueError("ids must be positive")
    return values


def _json_object(raw: str) -> dict:
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("must be a JSON object")
    return value


def _action_categories(raw: str) -> list[dict]:
    """[{"id", "title": {locale: 낱말}, "description": {...}}] — 앱의 특별행동 탭."""
    value = json.loads(raw)
    if not isinstance(value, list) or not value:
        raise ValueError("must be a non-empty JSON array")
    for item in value:
        if not isinstance(item, dict) or not str(item.get("id", "")).strip():
            raise ValueError("every category needs an id")
        title = item.get("title")
        if not isinstance(title, dict) or not str(title.get("ko", "")).strip():
            raise ValueError(f"category {item.get('id')} needs a ko title")
    return value


# ---- 앱이 읽는 값(2026-10-05, 마이그레이션 115). 앱에 박혀 있던 값을 옮겼다 — 바꿔도 재심사가 없다.
CALL_TURN_LIMIT = AppSetting(
    "game.call_turn_limit",
    _integer(minimum=1),
    is_public=True,
    description="미션 통화 한 판의 턴 수. 앱이 남은 턴과 안내 문구에 쓴다",
)
GUEST_CALL_TURN_LIMIT = AppSetting(
    "game.guest_call_turn_limit",
    _integer(minimum=0),
    is_public=True,
    description="게스트가 앱 전체에서 보낼 수 있는 통화 턴 수. 앱이 센다",
)
GIRLFRIEND_STAGE = AppSetting(
    "game.girlfriend_stage",
    _integer(minimum=1),
    is_public=True,
    description="이 단계에 이르면 여자친구다(채팅·모닝콜·옷장이 열린다)",
)
EXPLORE_PREFERRED_ORDER = AppSetting(
    "explore.preferred_order",
    _ordered_ids,
    is_public=True,
    description="탐색에서 앞에 세울 캐릭터 id(쉼표 구분, 이 순서). 나머지는 서버 순서",
)
IOS_MIN_VERSION = AppSetting(
    "app.min_version.ios",
    _version,
    is_public=True,
    description="iOS 최소 버전. 이보다 낮으면 업데이트를 강제한다. 0 이면 막지 않는다",
)
ANDROID_MIN_VERSION = AppSetting(
    "app.min_version.android",
    _version,
    is_public=True,
    description="Android 최소 버전. 이보다 낮으면 업데이트를 강제한다. 0 이면 막지 않는다",
)
VOICE_GATE = AppSetting(
    "voice.gate",
    _json_object,
    is_public=True,
    description="앱(iOS·Android) 음성 입력 감지 기준(JSON)",
)
VOICE_GATE_WEB = AppSetting(
    "voice.gate.web",
    _json_object,
    is_public=True,
    description="웹 음성 입력 감지 기준(JSON). 앱과 기준이 다르다",
)
ACTION_CATEGORIES = AppSetting(
    "action.categories",
    _action_categories,
    is_public=True,
    description="특별행동 탭(JSON 배열, 표시 순서). id 는 character_action.action_category 와 같다",
)

#: 인앱결제 상품 매핑에서 플랫폼 이름. 키는 이 둘뿐이다.
IAP_PLATFORMS = ("ios", "android")


def _iap_products(raw: str) -> dict[str, dict[int, str]]:
    """`{"ios": {"<package id>": "<스토어 상품 ID>"}, "android": {...}}`.

    플랫폼 안에서 스토어 상품 ID 가 겹치면 거절한다 — 한 상품이 두 패키지로 풀리면
    결제 하나에 어느 크레딧을 줄지 정할 수 없다.
    """
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("must be a JSON object")
    unknown = set(value) - set(IAP_PLATFORMS)
    if unknown:
        raise ValueError(f"unknown platforms: {sorted(unknown)}")
    parsed: dict[str, dict[int, str]] = {}
    for platform in IAP_PLATFORMS:
        mapping = value.get(platform) or {}
        if not isinstance(mapping, dict):
            raise ValueError(f"{platform} must be a JSON object")
        items: dict[int, str] = {}
        for package_id, product_id in mapping.items():
            pid = int(str(package_id).strip())
            if pid <= 0 or not isinstance(product_id, str) or not product_id.strip():
                raise ValueError(f"{platform}: bad entry {package_id!r}")
            items[pid] = product_id.strip()
        if len(set(items.values())) != len(items):
            raise ValueError(f"{platform}: a store product maps to two packages")
        parsed[platform] = items
    return parsed


# ---- 인앱결제(2026-10-07, 마이그레이션 120, ADR-0031)
IAP_ENABLED = AppSetting(
    "payment.iap_enabled",
    _flag,
    is_public=True,
    description="앱 인앱결제(애플·구글) 크레딧 구매를 연다. false 면 검증·지급 라우트가 503 이다(환불 회수는 계속 받는다)",
)
IAP_PRODUCTS = AppSetting(
    "iap.products",
    _iap_products,
    is_public=True,
    description='크레딧 패키지 id → 스토어 상품 ID(JSON). {"ios":{"5":"com.dokilabs.credits.110"},"android":{"5":"credits_110"}}',
)


# ---- 해외 접속자 무료(2026-10-07, 마이그레이션 121). 판정은 `services.pricing.viewer_pays_nothing`.
PRICING_OVERSEAS_FREE = AppSetting(
    "pricing.overseas_free",
    _flag,
    is_public=False,
    description="해외(KR 아님) 접속자는 크레딧이 드는 모든 것(유료 숏츠·갤러리·특별행동·사진·상품)을 무료로 쓴다. false 면 해외도 유료",
)


# ---- 웹 무료 규칙의 회원별 하루 상한(2026-10-07, 마이그레이션 124). 판정은 `services.web_free`.
# 웹만 센다(앱은 상한이 없다). 날짜는 한국 자정에 바뀐다. 웹 화면이 남은 수를 그리라고 공개한다.
WEB_DAILY_FREE_PHOTO_UNLOCKS = AppSetting(
    "web.daily_free_photo_unlocks",
    _integer(minimum=0),
    is_public=True,
    description="웹에서 회원이 하루(KST)에 크레딧 없이 풀 수 있는 채팅 사진 수. 0 이면 무료 해금을 막는다",
)
WEB_DAILY_FREE_SPECIAL_CLIPS = AppSetting(
    "web.daily_free_special_clips",
    _integer(minimum=0),
    is_public=True,
    description="웹에서 회원이 하루(KST)에 크레딧 없이 열 수 있는 특별행동(private 제외) 수",
)
WEB_DAILY_CALL_REPLIES = AppSetting(
    "web.daily_call_replies",
    _integer(minimum=0),
    is_public=True,
    description="웹에서 회원이 하루(KST)에 통화 중 받을 수 있는 AI 답장 수. 오프닝은 세지 않는다",
)


def _code_set(*, length: int) -> Callable[[str], frozenset[str]]:
    """쉼표로 구분한 영문·숫자 코드(대문자로 맞춘다). 빈 문자열은 빈 집합이다."""

    def parse(raw: str) -> frozenset[str]:
        values = frozenset(part.strip().upper() for part in raw.split(",") if part.strip())
        for value in values:
            if not value.isalnum() or not 1 <= len(value) <= length:
                raise ValueError(f"invalid code: {value!r}")
        return values

    return parse


def _word_set(raw: str) -> frozenset[str]:
    """쉼표로 구분한 관찰 키(`hand.finger_heart` 꼴). 빈 문자열은 빈 집합이다."""
    values = frozenset(part.strip() for part in raw.split(",") if part.strip())
    for value in values:
        if not all(ch.isalnum() or ch in "._" for ch in value) or "." not in value:
            raise ValueError(f"invalid observation key: {value!r}")
    return values


# ---- 캐릭터가 먼저 건네는 한마디(2026-10-14, 마이그레이션 140). `services.conversation.call_aside`.
CALL_REACTION_ENABLED = AppSetting(
    "call.reaction.enabled",
    _flag,
    is_public=True,
    description="통화 중 사용자 행동을 보고 캐릭터가 먼저 한마디 건네는 기능을 켠다",
)
CALL_REACTION_KEYS = AppSetting(
    "call.reaction.keys",
    _word_set,
    is_public=True,
    description="캐릭터가 먼저 반응하는 행동(관찰 키, 쉼표 구분). 대화 중 저절로 나오는 표정은 넣지 않는다",
)
CALL_REACTION_MIN_INTERVAL = AppSetting(
    "call.reaction.min_interval_seconds",
    _integer(minimum=5),
    is_public=True,
    description="먼저 건넨 한마디 사이 최소 간격(초). 여자친구·스테이지 공통",
)
CALL_REACTION_STAGE_MAX = AppSetting(
    "call.reaction.stage_max",
    _integer(minimum=0),
    is_public=True,
    description="턴 제한이 있는 스테이지 통화 한 판에서 먼저 건넬 수 있는 수. 여자친구 통화는 세지 않는다",
)
CALL_REACTION_QUIET = AppSetting(
    "call.reaction.quiet_seconds",
    _integer(minimum=0),
    is_public=True,
    description="앱이 반응을 요청하기 전에 기다리는 조용한 시간(초). 말하는 중·답 받는 중이면 요청하지 않는다",
)


# ---- 해외 성인 콘텐츠 자기 신고(2026-10-07, 마이그레이션 119). 국내(KR)는 본인인증만 본다.
ADULT_OVERSEAS_SELF_DECLARE_ENABLED = AppSetting(
    "adult.overseas_self_declare_enabled",
    _flag,
    is_public=False,
    description="해외(KR 아님) 접속자가 '18세 이상' 자기 신고로 성인 콘텐츠를 보게 한다. false 면 해외도 본인인증만",
)
ADULT_BLOCKED_COUNTRIES = AppSetting(
    "adult.blocked_countries",
    _code_set(length=2),
    is_public=False,
    description="해외 성인 콘텐츠를 막을 나라(ISO 3166-1 alpha-2, 쉼표 구분). KR 은 적어도 무시한다",
)
ADULT_BLOCKED_US_REGIONS = AppSetting(
    "adult.blocked_us_regions",
    _code_set(length=3),
    is_public=False,
    description="성인 콘텐츠를 막을 미국 주(ISO 3166-2 하위 코드, 쉼표 구분). 성인 사이트 연령확인법 주",
)


def _country_currency(raw: str) -> dict[str, str]:
    """{"US": "USD", ..., "*": "USD"} — 해외 접속 국가별 결제 통화. "*" 는 그 밖의 나라."""
    from app.services.payment.region import (
        DEFAULT_COUNTRY_KEY,
        HOME_COUNTRY,
        MINOR_UNIT_EXPONENT,
    )

    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("must be a JSON object")
    if DEFAULT_COUNTRY_KEY not in value:
        raise ValueError('needs a "*" entry for countries not listed')
    result: dict[str, str] = {}
    for country, currency in value.items():
        key = str(country).strip().upper()
        if key != DEFAULT_COUNTRY_KEY and (len(key) != 2 or not key.isalpha()):
            raise ValueError(f"country must be ISO alpha-2: {country!r}")
        if key == HOME_COUNTRY:
            raise ValueError("KR is always paid by card in KRW")
        code = str(currency).strip().upper()
        if code not in MINOR_UNIT_EXPONENT or code == "KRW":
            raise ValueError(f"unsupported overseas currency: {currency!r}")
        result[key] = code
    return result


def _overseas_prices(raw: str) -> dict[str, dict[str, int]]:
    """{"5": {"USD": "0.99", "JPY": "120"}} → {"5": {"USD": 99, "JPY": 120}}.

    값은 사람이 읽는 금액(문자열)으로 적고, 여기서 통화의 최소 단위 정수로 바꾼다.
    최소 단위보다 잘게 적거나(JPY 120.5) 지원하지 않는 통화면 실패한다.
    """
    from app.services.payment.region import MINOR_UNIT_EXPONENT, to_minor

    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("must be a JSON object")
    result: dict[str, dict[str, int]] = {}
    for package_id, by_currency in value.items():
        if not str(package_id).isdigit() or int(package_id) <= 0:
            raise ValueError(f"package id must be a positive integer: {package_id!r}")
        if not isinstance(by_currency, dict):
            raise ValueError(f"package {package_id} needs a currency object")
        prices: dict[str, int] = {}
        for currency, amount in by_currency.items():
            code = str(currency).strip().upper()
            if code not in MINOR_UNIT_EXPONENT or code == "KRW":
                raise ValueError(f"unsupported overseas currency: {currency!r}")
            if not isinstance(amount, str):
                # 0.99 를 숫자로 적으면 float 로 읽혀 0.9899999… 가 될 수 있다.
                raise ValueError(f"write {code} price as a string like \"0.99\"")
            prices[code] = to_minor(amount, code)
        result[str(int(package_id))] = prices
    return result


# ---- 해외 결제(2026-10-07, 마이그레이션 118). 국가→통화와 상품별 현지 가격.
PAYMENT_OVERSEAS_COUNTRY_CURRENCY = AppSetting(
    "payment.overseas.country_currency",
    _country_currency,
    is_public=False,
    description='해외 접속 국가별 PayPal 결제 통화(JSON). "*" 는 표에 없는 나라. KR 은 적지 않는다(항상 카드·KRW)',
)
PAYMENT_OVERSEAS_PRICES = AppSetting(
    "payment.overseas.prices",
    _overseas_prices,
    is_public=False,
    description='해외(PayPal) 상품별 현지 가격(JSON). {"<package id>": {"USD": "0.99"}}. 가격이 없는 상품·통화는 해외에서 팔지 않는다',
)

# ---- 빌링키(저장한 카드) 등록·결제를 여는 나라(2026-10-28 결정, 마이그레이션 181). 지금은 KR 하나.
PAYMENT_BILLING_ALLOWED_COUNTRIES = AppSetting(
    "payment.billing.allowed_countries",
    _code_set(length=2),
    is_public=False,
    description="빌링키(저장한 카드) 등록·결제를 여는 접속 국가(ISO 3166-1 alpha-2, 쉼표 구분). 빈 값이면 아무 데서도 열지 않는다",
)

def _offerwall_providers(raw: str) -> dict:
    """공급자 키 → 포스트백 설정(JSON 객체). 검사는 `services.credit.offerwall.parse_providers`."""
    from app.services.credit.offerwall import parse_providers

    return parse_providers(raw)


# ---- 오퍼월(무료 충전소) 포스트백(2026-11-06, 마이그레이션 183). `services.credit.offerwall`.
# 서명 시크릿은 여기 두지 않는다 — 환경 설정 `OFFERWALL_SECRET_<키 대문자>`.
OFFERWALL_PROVIDERS = AppSetting(
    "offerwall.providers",
    _offerwall_providers,
    is_public=False,
    description=(
        '오퍼월 공급자별 포스트백 설정(JSON). {"<키>": {"enabled", "title", "launch_url", '
        '"user_param", "txn_param", "reward_param", "sign_param", "sign_fields", "sign_algo", '
        '"allowed_ips", "max_reward", "ok_body", "dup_body"}}. {} 이면 모두 꺼짐. docs/offerwall.md'
    ),
)


def _content_segments(raw: str):
    """회원 무리별 노출(JSON). 검사는 `services.content_segments.parse_segments`."""
    from app.services.content_segments import parse_segments

    return parse_segments(raw)


# ---- 회원 무리별 콘텐츠 노출(2026-11-08, 마이그레이션 193). `services.content_segments`.
ANDROID_CONTENT_IDENTITY_VERIFICATION_REQUIRED = AppSetting(
    "android.content_identity_verification_required",
    _flag,
    is_public=True,
    description="안드로이드에서 성인 등급 콘텐츠를 열 때 본인인증을 요구한다. false 면 미인증·비로그인도 열며 구매·지역·확인된 미성년 제한은 유지한다",
)

ANDROID_CONTENT_COHORTS_ENABLED = AppSetting(
    "android.content_cohorts_enabled",
    _flag,
    is_public=False,
    description="안드로이드에서 신규·기존 회원 콘텐츠 분기를 적용한다. false여도 관리자 미리보기·파일럿 제한은 유지한다",
)

CONTENT_SEGMENTS = AppSetting(
    "content.segments",
    _content_segments,
    is_public=False,
    description=(
        '회원 무리별 노출(JSON). {"preview_member_ids": [회원 id], "pilot_member_ids": [회원 id], "new_member_ids": [회원 id], '
        '"new_member_since": "ISO 시각+시간대", '
        '"characters": {"<id>": "preview|pilot|new|existing"}, "shorts": {"<id>": "preview|pilot|new|existing"}}. '
        '목록·탐색·검색·피드에서만 뺀다. {} 이면 모두에게 보인다'
    ),
)

ALL_SETTINGS: tuple[AppSetting, ...] = (
    ANDROID_CONTENT_IDENTITY_VERIFICATION_REQUIRED,
    ANDROID_CONTENT_COHORTS_ENABLED,
    SPECIAL_CLIP_PRICE,
    GUEST_CALL_LIMIT,
    GUEST_SHORTS_LIMIT,
    STAGE_MIN_CLIPS,
    PHOTO_COOLDOWN_TURNS,
    HIDDEN_CHARACTER_IDS,
    CONTENT_SEGMENTS,
    CREDIT_BONUS_EXPIRE_DAYS,
    CREDIT_PAID_EXPIRE_MONTHS,
    PAYMENT_SELF_CANCEL_DAYS,
    PREREGISTER_OFFER_ENABLED,
    PREREGISTER_BONUS_CREDITS,
    CALL_TURN_LIMIT,
    GUEST_CALL_TURN_LIMIT,
    GIRLFRIEND_STAGE,
    EXPLORE_PREFERRED_ORDER,
    IOS_MIN_VERSION,
    ANDROID_MIN_VERSION,
    VOICE_GATE,
    VOICE_GATE_WEB,
    ACTION_CATEGORIES,
    ADULT_OVERSEAS_SELF_DECLARE_ENABLED,
    ADULT_BLOCKED_COUNTRIES,
    ADULT_BLOCKED_US_REGIONS,
    PAYMENT_OVERSEAS_COUNTRY_CURRENCY,
    PAYMENT_OVERSEAS_PRICES,
    PAYMENT_BILLING_ALLOWED_COUNTRIES,
    IAP_ENABLED,
    IAP_PRODUCTS,
    PRICING_OVERSEAS_FREE,
    WEB_DAILY_FREE_PHOTO_UNLOCKS,
    WEB_DAILY_FREE_SPECIAL_CLIPS,
    WEB_DAILY_CALL_REPLIES,
    CALL_REACTION_ENABLED,
    CALL_REACTION_KEYS,
    CALL_REACTION_MIN_INTERVAL,
    CALL_REACTION_STAGE_MAX,
    CALL_REACTION_QUIET,
    CALL_CREDIT_COST,
    CALL_RETRY_COST,
    GIRLFRIEND_CALL_PER_MINUTE,
    SIGNUP_BONUS_CREDITS,
    CHAT_MESSAGE_COST,
    PRIVATE_ACTION_COST,
    IOS_PRIVATE_ACTIONS_ENABLED,
    ANDROID_ADULT_CONTENT_ENABLED,
    ANDROID_ALL_CHARACTERS_ENABLED,
    ANDROID_IDENTITY_VERIFICATION,
    ANDROID_HOME_ENABLED,
    HOME_NEW_CHARACTER_IDS,
    ANDROID_HOME_MEMBER_IDS,
    ANDROID_SHORTS_V2_ENABLED,
    ANDROID_SHORTS_V2_MEMBER_IDS,
    ANDROID_SHORTS_PLAY_FIRST,
    ANDROID_SHORTS_PLAY_FIRST_MEMBER_IDS,
    SHORTS_FEED_UNSEEN_FIRST,
    HOME_RANKING_ENABLED,
    HOME_DAILY_MEET_ENABLED,
    HOME_DAILY_MEET_IDS,
    UI_COPY,
    APP_LOCALES,
    AFFINITY_HIDDEN_AFTER_TURNS,
    AFFINITY_CATEGORIES,
    ATTENDANCE_ENABLED,
    ATTENDANCE_REWARDS,
    FEEDBACK_ENABLED,
    FEEDBACK_REWARD,
    FEEDBACK_RETRY_DAYS,
    FEEDBACK_MAX_ASKS,
    OFFERWALL_PROVIDERS,
)

_rows: dict[str, str] = {}
_loaded_at: float | None = None


def invalidate() -> None:
    """담아 둔 값을 버린다. 다음 `get` 이 DB 에서 다시 읽는다."""
    global _loaded_at
    _rows.clear()
    _loaded_at = None


def _parsed(setting: AppSetting[T], raw: str | None) -> T:
    if raw is None:
        logger.error("app setting row is missing: %s", setting.key)
        raise AppSettingMissing(setting.key, "row is missing")
    try:
        return setting.parse(raw)
    except (TypeError, ValueError) as exc:
        logger.error("app setting value is invalid: %s", setting.key)
        raise AppSettingInvalid(setting.key, str(exc)) from exc


async def get(db: AsyncSession, setting: AppSetting[T]) -> T:
    global _loaded_at
    now = time.monotonic()
    if _loaded_at is None or now - _loaded_at >= CACHE_TTL_SECONDS:
        rows = (await db.execute(select(AppConfig.key, AppConfig.value))).all()
        _rows.clear()
        _rows.update({key: value for key, value in rows})
        _loaded_at = now
    return _parsed(setting, _rows.get(setting.key))


async def read_in_transaction(
    db: AsyncSession, setting: AppSetting[T], *, for_update: bool = False
) -> T:
    stmt = select(AppConfig.value).where(AppConfig.key == setting.key)
    if for_update:
        stmt = stmt.with_for_update(read=True)
    return _parsed(setting, await db.scalar(stmt))
