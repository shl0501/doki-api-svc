"""스위트가 쓰는 운영 설정 행.

운영에서는 마이그레이션 099 가 넣는 행이다. 값은 그쪽과 같게 두되 둘만 다르다.

- `character.hidden_ids`: 비운다. 테스트는 id 1 부터 캐릭터를 만드는데 운영 값(1 숨김)이
  그대로 적용되면 목록·탐색 테스트가 설정 때문에 깨진다.
- `price.call_action_cost`: 097 이 넣는 행이라 여기서 함께 넣는다.
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.system.app_config import AppConfig
from app.services import app_settings

TEST_VALUES: dict[str, str] = {
    "price.call_action_cost": "10",
    "guest.call_limit": "3",
    "guest.shorts_limit": "3",
    "stage.min_clips": "10",
    "photo.cooldown_turns": "0",
    "character.hidden_ids": "",
    "content.segments": "{}",
    "android.content_identity_verification_required": "true",
    "android.content_cohorts_enabled": "true",
    "android.home_enabled": "false",
    "home.new_character_ids": "",
    "android.home_member_ids": "",
    "android.shorts_v2_enabled": "false",
    "android.shorts_v2_member_ids": "",
    "android.shorts_play_first_enabled": "false",
    "android.shorts_play_first_member_ids": "",
    "shorts.feed_unseen_first": "false",
    "home.ranking_enabled": "false",
    "home.daily_meet_enabled": "false",
    "home.daily_meet_ids": "",
    "ui.copy": "{}",
    "app.locales": '[{"tag":"ko-KR","label":"한국어","content_locale":"ko","device":["ko"]},{"tag":"en-US","label":"English","content_locale":"en","device":["en"]}]',
    "game.affinity_hidden_after_turns": "7",
    "game.affinity_categories": '{"INTEREST":{"ko":"관심","en":"Interest"}}',
    "credit.bonus_expire_days": "0",
    "credit.paid_expire_months": "12",
    "payment.self_cancel_days": "7",
    "promo.preregister.enabled": "true",
    "promo.preregister.bonus_credits": "30",
    "game.call_turn_limit": "10",
    "game.guest_call_turn_limit": "3",
    "game.girlfriend_stage": "3",
    "explore.preferred_order": "2,5,8",
    "app.min_version.ios": "0",
    "app.min_version.android": "0",
    "voice.gate": '{"open_level":380}',
    "voice.gate.web": '{"open_level":500}',
    "action.categories": '[{"id":"aegyo","title":{"ko":"애교"}}]',
    "adult.overseas_self_declare_enabled": "true",
    "adult.blocked_countries": "",
    "adult.blocked_us_regions": "TX,UT",
    # 마이그레이션 118 과 같은 모양. 유로권은 DE 하나만 둔다.
    "payment.overseas.country_currency": (
        '{"*":"USD","US":"USD","JP":"JPY","GB":"GBP","AU":"AUD","CA":"CAD","DE":"EUR"}'
    ),
    "payment.overseas.prices": (
        '{"5":{"USD":"0.99","JPY":"120","EUR":"0.99","GBP":"0.89","AUD":"1.49","CAD":"1.29"}}'
    ),
    # 마이그레이션 181 과 같은 값.
    "payment.billing.allowed_countries": "KR",
    # 운영(마이그레이션 120)은 false 로 넣는다. 스위트는 인앱결제 경로를 보려고 켠다.
    "payment.iap_enabled": "true",
    "iap.products": '{"ios":{"5":"com.dokilabs.credits.110"},"android":{"5":"credits_110"}}',
    # 운영(마이그레이션 121)은 true 로 넣는다. 스위트는 해외 PayPal·자기 신고 경로를 그대로
    # 보려고 끈다. 해외 무료 테스트(`test_overseas_free.py`)가 켜고 본다.
    "pricing.overseas_free": "false",
    # 마이그레이션 124 와 같은 값.
    "web.daily_free_photo_unlocks": "30",
    "web.daily_free_special_clips": "30",
    "web.daily_call_replies": "100",
    # 마이그레이션 140 과 같은 값.
    "call.reaction.enabled": "true",
    "call.reaction.keys": (
        "hand.finger_heart,hands.heart,hand.wave,eyes.wink,hand.v_sign,hand.thumbs_up"
    ),
    "call.reaction.min_interval_seconds": "30",
    "call.reaction.stage_max": "2",
    "call.reaction.quiet_seconds": "2",
    # 마이그레이션 147 은 30·30·30·200·10 으로 넣는다. 스위트는 통화·가입 과금을 끈 채로 둔다 —
    # 통화·로그인 테스트 수백 개가 잔액을 채우지 않고 돈다. 과금 테스트(`test_call_credit.py`)가 켜고 본다.
    "price.call_credit_cost": "0",
    "price.call_retry_cost": "30",
    "price.girlfriend_call_per_minute": "0",
    "promo.signup_bonus_credits": "0",
    # 마이그레이션 148 은 10 으로 넣는다. 채팅 테스트가 잔액 없이 돌도록 스위트는 끈다 —
    # 과금 테스트(`test_chat_message_credit.py`)가 켜고 본다.
    "price.chat_message_cost": "0",
    "price.private_action_cost": "10",
    "ios.private_actions_enabled": "false",
    # 마이그레이션 149 와 같은 값 — 안드로이드 성인 콘텐츠·본인인증 진입점은 꺼진 채, 모든 캐릭터는 켠 채.
    "android.adult_content_enabled": "false",
    "android.all_characters_enabled": "true",
    "android.identity_verification": "false",
    # 마이그레이션 147 과 같은 값.
    "promo.attendance.enabled": "true",
    "promo.attendance.rewards": "[10,10,20,20,30,30,50]",
    "promo.feedback.enabled": "true",
    "promo.feedback.reward": "30",
    "promo.feedback.retry_days": "3",
    "promo.feedback.max_asks": "3",
    # 마이그레이션 183 과 같은 값 — 공급자 없음(모두 꺼짐).
    "offerwall.providers": "{}",
}


async def seed_app_settings(db: AsyncSession) -> None:
    for setting in app_settings.ALL_SETTINGS:
        db.add(
            AppConfig(
                key=setting.key,
                value=TEST_VALUES[setting.key],
                is_public=setting.is_public,
                description=setting.description,
            )
        )
    await db.flush()


async def set_app_setting(db: AsyncSession, key: str, value: str) -> None:
    """한 행의 값을 바꾸고, 담아 둔 값을 버려 다음 읽기가 이 값을 보게 한다."""
    row = await db.scalar(select(AppConfig).where(AppConfig.key == key))
    if row is None:
        raise KeyError(key)
    row.value = value
    await db.flush()
    app_settings.invalidate()


async def delete_app_setting(db: AsyncSession, key: str) -> None:
    row = await db.scalar(select(AppConfig).where(AppConfig.key == key))
    if row is not None:
        await db.delete(row)
        await db.flush()
    app_settings.invalidate()
