"""회원 본인인증 결과와 캐릭터 이용 등급을 결합한 콘텐츠 접근 정책.

`android.content_identity_verification_required=false`면 활성화된 안드로이드에서만 본인인증 없이
콘텐츠를 연다(2026-11-16). 콘텐츠 등급·인증 기록·구매·지역·확인된 미성년 제한은 보존한다.
아래 인증 요구는 이 정책이 true이거나 누락·오류일 때 적용한다.

기본 정책에서 성인 등급(ADULT)을 보려면 두 가지가 **모두** 필요하다.

1. 본인인증을 마친 성인일 것 — 미성년 차단. `viewer_is_adult`.
2. 웹 클라이언트일 것 — 앱 스토어 정책(1.1.4) 차단. `client_is_web`.

앱(iOS·AND)은 성인인증을 마친 회원에게도 성인 콘텐츠를 내보내지 않는다. 성인
콘텐츠는 웹에서만 판다. 목록 필터를 만들 때는 두 조건을 합친 `viewer_sees_adult`
를 쓴다 — `viewer_is_adult` 를 직접 쓰면 플랫폼 축이 빠진다.

## 접속 지역(2026-10-07)

"성인인가"는 접속 지역(`services.viewer_region`, CloudFront 헤더)에 따라 근거가 다르다.

- 국내(KR, 헤더 없음 포함): 본인인증(KCP)을 마친 성인만. 바뀌지 않았다.
- 해외: 원격 설정(`adult.blocked_countries`·`adult.blocked_us_regions`)에 걸리면 누구도
  못 본다(본인인증 성인도). 아니면 본인인증 성인이거나, "18세 이상" 자기 신고
  (`member.adult_self_declared_at`)를 한 회원이면 본다. 본인인증으로 미성년이 확인된
  회원은 신고해도 막는다. `adult.overseas_self_declare_enabled=false` 면 해외도 본인인증만.
- 이 세 행이 없거나 값이 틀리면 그 행에 기대는 판정만 닫는다(오류 로그를 남긴다). 차단 나라를
  모르면 해외 전체를, 차단 주를 모르면 미국 전체를 막고, 신고 스위치를 모르면 꺼짐으로 본다.

해외 자기 신고에도 프로필 생년월일상 만 18세 이상이어야 한다. 생년월일 없는 게스트와
만 16~17세 회원은 신고할 수 없고, 익명(토큰 없음)은 어디서든 성인이 아니다.

## 안드로이드(2026-10-21)

`android.adult_content_enabled` 가 켜지면 안드로이드는 성인 축에서 **웹과 같다**
(`adult_platform`). 성인 등급 캐릭터·쇼츠·게시글이 목록에 실리고, 본인인증 성인이 아니면
원본 주소 없이 잠긴 채로 간다(웹과 같은 흐린 사본·축소본만). 소비(프로필·통화·채팅·재생)는
웹처럼 본인인증 성인 검사를 받는다. 꺼져 있으면 오늘처럼 앱으로 본다. iOS·헤더 없음은
스위치와 무관하게 오늘과 같다.
"""

from __future__ import annotations

import logging
from datetime import date

from sqlalchemy import ColumnElement, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.errors import Forbidden
from app.config import get_settings
from app.models.character.character import Character
from app.models.credit.product import Product, ProductShorts
from app.models.media.media import Media
from app.models.shorts.shorts import Shorts
from app.models.member.member import Member
from app.services import app_settings
from app.services.client_platform import (
    client_gets_special_actions,
    client_is_android,
    client_is_web,
)
from app.services.identity import get_identity, is_adult
from app.services.member.age import is_at_least_age
from app.services.viewer import Viewer
from app.services.viewer_region import ViewerRegion, current_viewer_region


logger = logging.getLogger(__name__)

AUDIENCE_ALL = "ALL"
AUDIENCE_ADULT = "ADULT"

IDENTITY_VERIFICATION_REQUIRED = "IDENTITY_VERIFICATION_REQUIRED"
ADULT_REQUIRED = "ADULT_REQUIRED"
PLATFORM_RESTRICTED = "PLATFORM_RESTRICTED"
ADULT_SELF_DECLARATION_REQUIRED = "ADULT_SELF_DECLARATION_REQUIRED"
REGION_RESTRICTED = "REGION_RESTRICTED"

#: 클라이언트가 성인 잠금 위에 무엇을 그릴지(`adult_gate`). None 이면 열려 있다.
ADULT_GATE_IDENTITY = "identity"
ADULT_GATE_SELF_DECLARE = "self_declare"
ADULT_GATE_BLOCKED = "blocked"
ADULT_GATE_UNDERAGE = "underage"

_GATE_BY_CODE = {
    IDENTITY_VERIFICATION_REQUIRED: ADULT_GATE_IDENTITY,
    ADULT_REQUIRED: ADULT_GATE_UNDERAGE,
    ADULT_SELF_DECLARATION_REQUIRED: ADULT_GATE_SELF_DECLARE,
    REGION_RESTRICTED: ADULT_GATE_BLOCKED,
}


class ContentAccessDenied(Forbidden):
    """성인·지역 등급 판정이 거절했다. 응답은 403 `{code, message}` 이고, 자기 신고처럼
    「다른 길로 가라」는 자리는 409 로 던진다."""

    detail_form = "object"

    def __init__(self, code: str, message: str, *, status_code: int = 403) -> None:
        self.code = code
        self.status_code = status_code
        super().__init__(message)


async def region_blocks_adult(db: AsyncSession, region: ViewerRegion) -> bool:
    """해외 접속 지역이 원격 설정의 차단 목록에 걸리는가. 국내는 늘 False.

    차단 목록 행이 없거나 틀리면 그 목록이 덮는 지역을 막는다(fail closed).
    """
    if region.is_domestic:
        return False
    try:
        blocked_countries = await app_settings.get(db, app_settings.ADULT_BLOCKED_COUNTRIES)
    except app_settings.AppSettingError:
        logger.error("adult.blocked_countries is unavailable; overseas adult content locked")
        return True
    if region.country in blocked_countries:
        return True
    if region.country != "US":
        return False
    if region.subdivision is None:
        # 미국인데 주를 모른다 — 차단 주일 수 있으므로 막는다(fail closed).
        return True
    try:
        blocked_regions = await app_settings.get(db, app_settings.ADULT_BLOCKED_US_REGIONS)
    except app_settings.AppSettingError:
        logger.error("adult.blocked_us_regions is unavailable; US adult content locked")
        return True
    return region.subdivision in blocked_regions


async def overseas_self_declare_enabled(db: AsyncSession) -> bool:
    """해외 자기 신고를 받는가(`adult.overseas_self_declare_enabled`). 행이 없거나 틀리면 꺼짐."""
    try:
        return await app_settings.get(db, app_settings.ADULT_OVERSEAS_SELF_DECLARE_ENABLED)
    except app_settings.AppSettingError:
        logger.error("adult.overseas_self_declare_enabled is unavailable; self declaration off")
        return False


async def _adult_denial(
    db: AsyncSession, member_id: int | None, *, viewer: Viewer | None = None
) -> ContentAccessDenied | None:
    """성인 콘텐츠를 볼 자격(플랫폼 축 제외)이 없으면 그 이유, 있으면 None.

    `viewer` 를 주지 않으면 지금 요청의 접속 국가를 쓴다(`app.services.viewer`).
    """
    region = current_viewer_region() if viewer is None else viewer.region
    if not region.is_domestic and await region_blocks_adult(db, region):
        return ContentAccessDenied(
            REGION_RESTRICTED,
            "이 지역에서는 성인 콘텐츠를 볼 수 없습니다.",
        )
    # 인증 기록을 만들어 내지 않는다. 콘텐츠 정책과 실제 본인인증 상태는 별개다.
    identity = await get_identity(db, member_id) if member_id is not None else None
    if identity is not None and identity.verified_at is not None:
        if is_adult(identity):
            return None
        return ContentAccessDenied(
            ADULT_REQUIRED,
            "미성년 회원은 성인 콘텐츠를 이용할 수 없습니다.",
        )
    android = client_is_android() if viewer is None else viewer.is_android
    if android:
        try:
            verification_required = await app_settings.get(
                db, app_settings.ANDROID_CONTENT_IDENTITY_VERIFICATION_REQUIRED
            )
        except app_settings.AppSettingError:
            verification_required = True
        if not verification_required:
            return None
    if member_id is None:
        if region.is_domestic:
            return ContentAccessDenied(
                IDENTITY_VERIFICATION_REQUIRED,
                "성인 콘텐츠를 이용하려면 로그인 후 본인인증이 필요합니다.",
            )
        return ContentAccessDenied(
            ADULT_SELF_DECLARATION_REQUIRED,
            "성인 콘텐츠를 이용하려면 로그인 후 18세 이상임을 확인해 주세요.",
        )
    member = await db.get(Member, member_id)
    if region.is_domestic or not await overseas_self_declare_enabled(db):
        return ContentAccessDenied(
            IDENTITY_VERIFICATION_REQUIRED,
            "성인 콘텐츠를 이용하려면 본인인증이 필요합니다.",
        )
    # 가입 기준은 16세이지만 해외 성인 잠금은 18세 이상에게만 연다.
    # 생년월일이 없는 게스트도 자기 신고로 우회하지 못한다.
    if member is None or member.birth_date is None or not is_at_least_age(
        member.birth_date, 18, date.today()
    ):
        return ContentAccessDenied(
            ADULT_REQUIRED,
            "18세 미만 회원은 성인 콘텐츠를 이용할 수 없습니다.",
        )
    declared_at = member.adult_self_declared_at
    if declared_at is not None:
        return None
    return ContentAccessDenied(
        ADULT_SELF_DECLARATION_REQUIRED,
        "성인 콘텐츠를 이용하려면 18세 이상임을 확인해 주세요.",
    )


async def adult_gate(db: AsyncSession, member_id: int | None) -> str | None:
    """클라이언트가 성인 잠금 위에 그릴 안내. 성인 콘텐츠를 볼 수 있으면 None.

    `identity`(본인인증) · `self_declare`(18세 이상 확인) · `blocked`(이 지역 불가)
    · `underage`(연령 미달).
    플랫폼 축(앱)은 따로다 — 앱은 성인 항목을 받지 않는다.
    """
    denial = await _adult_denial(db, member_id)
    return None if denial is None else _GATE_BY_CODE[denial.code]


async def viewer_is_adult(db: AsyncSession, member_id: int | None) -> bool:
    """성인 콘텐츠를 볼 자격이 있으면 True. 본인인증 요구 여부는 콘텐츠 정책을 따른다.

    본인인증 요구가 꺼져 있으면 익명·미인증도 허용한다. 실제 인증 여부를 뜻하지 않는다.
    """
    return await _adult_denial(db, member_id) is None


async def android_adult_content_enabled(
    db: AsyncSession, *, viewer: Viewer | None = None
) -> bool:
    """안드로이드 요청이고 `android.adult_content_enabled` 가 켜졌는가. 행이 없거나 틀리면 꺼짐."""
    is_android = client_is_android() if viewer is None else viewer.is_android
    if not is_android:
        return False
    try:
        return await app_settings.get(db, app_settings.ANDROID_ADULT_CONTENT_ENABLED)
    except app_settings.AppSettingError:
        return False


async def adult_platform(db: AsyncSession, *, viewer: Viewer | None = None) -> bool:
    """성인 콘텐츠를 다룰 수 있는 플랫폼인가 — 웹, 또는 스위치가 켜진 안드로이드.

    `viewer` 를 주지 않으면 지금 요청의 플랫폼을 쓴다(`app.services.viewer`).
    """
    is_web = client_is_web() if viewer is None else viewer.is_web
    return is_web or await android_adult_content_enabled(db, viewer=viewer)


async def viewer_sees_adult(db: AsyncSession, member_id: int | None) -> bool:
    """목록 필터용 — 성인 콘텐츠를 받아도 되는 요청인가. 성인 플랫폼 + 인증된 성인만 True."""
    if not await adult_platform(db):
        return False
    return await viewer_is_adult(db, member_id)


async def viewer_lists_adult_items(db: AsyncSession) -> bool:
    """탐색·목록 노출용(비동기) — `viewer_lists_adult` 에 안드로이드 스위치를 더한 것.

    목록 쿼리는 이것을 쓴다. 동기 `viewer_lists_adult` 는 DB 를 못 여는 iOS 숨김 판정
    (`hidden_from_client`)에만 남는다 — 그 길은 안드로이드가 타지 않는다.
    """
    return await adult_platform(db)


async def adult_lock_reason(db: AsyncSession, member_id: int | None) -> str | None:
    """이 요청이 성인 항목을 열 수 없으면 그 `lock_reason`, 열 수 있으면 None. 요청마다 한 번 부른다."""
    return await audience_lock_reason(
        db, audience_rating=AUDIENCE_ADULT, member_id=member_id
    )


def viewer_lists_adult() -> bool:
    """탐색·목록 노출용 — 웹은 인증 전에도 성인 항목을 내려 준다.

    웹 클라이언트가 `audience_rating` 을 보고 흐림(모자이크) + 성인인증 안내를
    그리기 위한 축이다. 앱은 스토어 정책(1.1.4)상 목록에서도 숨긴다.
    노출까지만이다 — 재생·좋아요·통화 같은 소비는 여전히
    `require_audience_access` 가 인증 성인을 요구한다.
    """
    return client_is_web()


def hidden_from_client(
    audience_rating: str | None, action_category: str | None = None
) -> bool:
    """앱 응답에서 **항목 자체를 빼야** 하는가 — 웹이 아닌 요청에서 성인 등급이거나
    `private`(스페셜) 분류인 특별행동.

    잠금(`platform_restricted`)으로 내려 보내면 앱이 19+ 배지를 단 카드를 그린다.
    스토어 심사(Google Play·App Store 1.1.4)는 그 흔적도 성인 콘텐츠 노출로 본다 —
    앱에는 목록에서 아예 빼서 보낸다. `private` 분류는 등급과 무관하게 수위가 가장 높은
    묶음이라 함께 뺀다. 웹은 그대로 받는다. 앱에 다시 보내려면 여기만 고친다(앱 빌드 불필요).
    """
    # 지역 import — `app.services.character` 패키지가 이 모듈을 다시 import 해서
    # 모듈 첫머리에 두면 순환 import 로 서버가 뜨지 않는다(2026-10-07 배포 실패).
    from app.services.character.action_category import (
        PRIVATE_ACTION_CATEGORY,
        resolve_action_category,
    )

    if viewer_lists_adult():
        return False
    if audience_rating == AUDIENCE_ADULT:
        return True
    return (
        action_category is not None
        and resolve_action_category(action_category) == PRIVATE_ACTION_CATEGORY
    )


async def app_hidden_media_ids(db: AsyncSession, media_ids) -> set[int]:
    """iOS 응답에서 빼야 하는 파일 id — media.app_hidden 이 켜진 것. 웹·안드로이드면 늘 빈 집합.

    성인 등급과 다른 축이다. 등급은 웹에서도 성인인증을 요구하지만, 이 표시는 App Store
    1.1.4 만 본다 — iOS 에서 빼고 웹·안드로이드는 누구에게나 그대로 준다(#131 과 같은 선).
    항목을 잠그지 않고 **뺀다**. 잠금 카드도 심사에서는 노출로 본다.

    예전에는 웹이 아니면 모두 뺐다. 특별행동만 안드로이드에 풀려(#131) 단계 사진·영상·
    이야기 사진은 안드로이드에서 여전히 빠졌고, 이서연 2·3단계 카드가 1단계(프로필) 사진으로 보였다.
    """
    if client_gets_special_actions():
        return set()
    ids = {int(i) for i in media_ids if i is not None}
    if not ids:
        return set()
    return set(
        await db.scalars(
            select(Media.id).where(Media.id.in_(ids), Media.app_hidden.is_(True))
        )
    )


def special_action_hidden_from_client(
    audience_rating: str | None,
    action_category: str | None = None,
    *,
    ios_private_allowed: bool = False,
) -> bool:
    """통화 특별행동 시트에서 항목을 뺄지. 웹·안드로이드는 웹과 똑같이 받는다.

    iOS(헤더 없음 포함)만 `hidden_from_client` 규칙(성인·스페셜 제외)을 따른다.
    안드로이드에 성인 등급 행동이 내려가도 소비는 `require_audience_access` 가 막고,
    앱은 `android.store.adult_content` 가 꺼져 있으면 목록에서 뺀다.

    `ios_private_allowed`(`app_config.ios.private_actions_enabled`, 2026-10-21)가 참이면 iOS 도
    스페셜(private) 분류를 받는다 — 성인 등급은 여전히 뺀다. 값은 `ios_private_actions_enabled`
    로 읽어 넘긴다(이 함수는 DB 를 열지 않는다).
    """
    if client_gets_special_actions():
        return False
    return hidden_from_client(audience_rating, None if ios_private_allowed else action_category)


async def ios_private_actions_enabled(db: AsyncSession) -> bool:
    """iOS 에도 스페셜(private) 특별행동을 보내는가. 행이 없거나 틀리면 꺼짐(오늘의 숨김)."""
    try:
        return await app_settings.get(db, app_settings.IOS_PRIVATE_ACTIONS_ENABLED)
    except app_settings.AppSettingError:
        return False


async def app_hidden_special_action_media_ids(db: AsyncSession, media_ids) -> set[int]:
    """특별행동 시트에서 뺄 파일 id. 이제 [app_hidden_media_ids] 와 같은 규칙이다."""
    return await app_hidden_media_ids(db, media_ids)


async def require_audience_access(
    db: AsyncSession,
    *,
    audience_rating: str,
    member_id: int | None,
    viewer: Viewer | None = None,
) -> None:
    """영상처럼 캐릭터와 별도 등급을 가진 자산의 성인 접근을 검사한다."""
    if audience_rating != AUDIENCE_ADULT:
        return
    if not await adult_platform(db, viewer=viewer):
        host = get_settings().web_host
        where = f"웹({host})" if host else "웹"
        raise ContentAccessDenied(
            PLATFORM_RESTRICTED,
            f"이 콘텐츠는 {where}에서만 이용할 수 있습니다.",
        )
    denial = await _adult_denial(db, member_id, viewer=viewer)
    if denial is not None:
        raise denial


_LOCK_REASON_BY_CODE = {
    PLATFORM_RESTRICTED: "platform_restricted",
    IDENTITY_VERIFICATION_REQUIRED: "identity_verification_required",
    ADULT_REQUIRED: "adult_required",
    ADULT_SELF_DECLARATION_REQUIRED: "self_declaration_required",
    REGION_RESTRICTED: "region_restricted",
}


async def audience_lock_reason(
    db: AsyncSession, *, audience_rating: str, member_id: int | None
) -> str | None:
    try:
        await require_audience_access(
            db, audience_rating=audience_rating, member_id=member_id
        )
    except ContentAccessDenied as exc:
        return _LOCK_REASON_BY_CODE[exc.code]
    return None


def audience_filter(*, adult: bool) -> ColumnElement[bool]:
    """목록 쿼리에 붙이는 등급 조건. 성인은 두 등급을 모두 볼 수 있다."""
    return (
        Character.audience_rating.in_((AUDIENCE_ALL, AUDIENCE_ADULT))
        if adult
        else Character.audience_rating == AUDIENCE_ALL
    )


def item_audience_filter(
    column: InstrumentedAttribute[str], *, adult: bool
) -> ColumnElement[bool]:
    """쇼츠·게시글처럼 **항목 단위** 등급을 가진 테이블의 목록 조건.

    캐릭터는 전체 이용가인데 몇 편만 성인용인 경우를 거른다(예: 이서연의 일부
    게시물). 캐릭터 단위 `audience_filter` 와 겹쳐 걸어야 한다 — 이 조건은
    캐릭터 등급을 보지 않는다.
    """
    return (
        column.in_((AUDIENCE_ALL, AUDIENCE_ADULT))
        if adult
        else column == AUDIENCE_ALL
    )


async def require_character_access(
    db: AsyncSession,
    *,
    character_id: int,
    member_id: int | None,
    viewer: Viewer | None = None,
) -> Character | None:
    """캐릭터가 없으면 None, 있되 성인 등급을 못 보면 이유가 있는 거절을 낸다."""
    character = await db.get(Character, character_id)
    if character is None:
        return None
    if character.audience_rating != AUDIENCE_ADULT:
        return character

    await require_audience_access(
        db,
        audience_rating=character.audience_rating,
        member_id=member_id,
        viewer=viewer,
    )
    return character


async def require_character_ref_access(
    db: AsyncSession,
    *,
    character_ref: str,
    member_id: int | None,
) -> Character | None:
    """숫자 id 또는 handle을 받는 채팅 경로용 접근 검사."""
    identity = (
        Character.id == int(character_ref)
        if character_ref.isdigit()
        else Character.handle == character_ref
    )
    character = await db.scalar(select(Character).where(identity))
    if character is None:
        return None
    return await require_character_access(
        db, character_id=character.id, member_id=member_id
    )


async def require_product_access(
    db: AsyncSession, *, product_id: int, member_id: int
) -> Product | None:
    """상품에 묶인 콘텐츠 중 하나라도 ADULT면 성인만 구매할 수 있다."""
    product = await db.get(Product, product_id)
    if product is None:
        return None
    adult_character_id = await db.scalar(
        select(Character.id)
        .join(Shorts, Shorts.character_id == Character.id)
        .join(ProductShorts, ProductShorts.shorts_id == Shorts.id)
        .where(
            ProductShorts.product_id == product_id,
            # 캐릭터가 성인용이든, 전체 이용가 캐릭터의 성인용 편이든 같다.
            (Character.audience_rating == AUDIENCE_ADULT)
            | (Shorts.audience_rating == AUDIENCE_ADULT),
        )
        .limit(1)
    )
    if adult_character_id is not None:
        await require_audience_access(
            db, audience_rating=AUDIENCE_ADULT, member_id=member_id
        )
    return product
