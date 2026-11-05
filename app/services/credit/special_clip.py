"""특별행동 영상의 크레딧 해금과 영구 소유 권한.

2026-10-21 대표 지시로 규칙이 바뀌었다(앱·웹 같게). 여자친구 전에는 하나도 열지 않고(라우트가
403 `GIRLFRIEND_REQUIRED`), 여자친구에게 private 가 아닌 탭은 access_tier 와 무관하게 무료로 열려
있다. 사는 것은 private 뿐이고 가격은 `price.private_action_cost` 다(행동마다 정한 가격이 있으면
그 값). 해외 접속자 무료는 그대로다.

예전 웹 무료 규칙(private 가 아닌 유료를 0 크레딧 소장 행으로 열고 하루 상한으로 세던 것)은 이
경로에서 더 오지 않는다 — private 가 아닌 것은 살 필요가 없어졌다. 이미 남은 0 크레딧 소장 행은
그대로 소장으로 읽는다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import DomainError
from app.models.character.character_action import CharacterAction
from app.models.character.character_clip import CharacterClip, ClipStatus
from app.models.credit.special_clip_entitlement import MemberSpecialClipEntitlement
from app.models.credit.user_credit import UserCredit
from app.models.media.file_store import FileStore
from app.services import app_settings
from app.services.credit.ledger import _locked_user_credit, spend_credits
from app.services.character.action_category import resolve_action_category
from app.services.pricing import viewer_pays_nothing


class SpecialClipCommerceError(DomainError, ValueError):
    """`SPECIAL_CLIP_NOT_FOUND` 은 404, 나머지 코드는 409. 본문은 `{code, message, **context}`."""

    def __init__(self, code: str, message: str, **context: object) -> None:
        self.code = code
        self.status_code = 404 if code == "SPECIAL_CLIP_NOT_FOUND" else 409
        self.context = context
        super().__init__(message, extra=context)


@dataclass(frozen=True)
class SpecialClipAsset:
    kind: str
    id: int
    character_id: int
    label: str
    access_tier: str
    audience_rating: str
    #: `resolve_action_category` 를 거친 탭 id. 웹 무료 여부(`private` 만 유료)를 가른다.
    action_category: str = ""

    @property
    def ref(self) -> str:
        return f"{self.kind}:{self.id}"


@dataclass(frozen=True)
class SpecialClipPurchaseResult:
    #: 해외 접속자 무료(`services.pricing`)로 연 경우 None 이다 — 영구 소장 기록을 남기지 않는다.
    entitlement: MemberSpecialClipEntitlement | None
    wallet: UserCredit
    asset: SpecialClipAsset
    already_purchased: bool


def parse_asset_ref(asset_ref: str) -> tuple[str, int]:
    kind, separator, raw_id = asset_ref.partition(":")
    if separator != ":" or kind not in {"clip", "action"}:
        raise SpecialClipCommerceError(
            "SPECIAL_CLIP_NOT_FOUND", "특별행동 영상을 찾을 수 없습니다."
        )
    try:
        asset_id = int(raw_id)
    except ValueError as exc:
        raise SpecialClipCommerceError(
            "SPECIAL_CLIP_NOT_FOUND", "특별행동 영상을 찾을 수 없습니다."
        ) from exc
    if asset_id <= 0:
        raise SpecialClipCommerceError(
            "SPECIAL_CLIP_NOT_FOUND", "특별행동 영상을 찾을 수 없습니다."
        )
    return kind, asset_id


async def get_special_clip_asset(
    db: AsyncSession, *, character_id: int, asset_ref: str, for_update: bool = False
) -> SpecialClipAsset | None:
    kind, asset_id = parse_asset_ref(asset_ref)
    if kind == "clip":
        from app.models.character.character_stage import CharacterStage

        stmt = (
            select(CharacterClip, CharacterStage.character_id)
            .join(CharacterStage, CharacterStage.id == CharacterClip.character_stage_id)
            .where(
                CharacterClip.id == asset_id,
                CharacterStage.character_id == character_id,
                CharacterClip.status == ClipStatus.LIVE,
            )
        )
        if for_update:
            stmt = stmt.with_for_update(read=True)
        row = (await db.execute(stmt)).first()
        if row is None:
            return None
        clip, owner_id = row
        return SpecialClipAsset(
            kind="clip",
            id=clip.id,
            character_id=owner_id,
            label=clip.title or clip.clip_key,
            access_tier=clip.access_tier,
            audience_rating=clip.audience_rating,
            action_category=resolve_action_category(clip.action_category, clip.clip_key),
        )

    stmt = select(CharacterAction).where(
        CharacterAction.id == asset_id,
        CharacterAction.character_id == character_id,
        CharacterAction.is_active.is_(True),
    )
    if for_update:
        stmt = stmt.with_for_update(read=True)
    action = await db.scalar(stmt)
    if action is None:
        return None
    return SpecialClipAsset(
        kind="action",
        id=action.id,
        character_id=action.character_id,
        label=action.label,
        access_tier=action.access_tier,
        audience_rating=action.audience_rating,
        action_category=resolve_action_category(action.action_category),
    )


async def special_clip_price(db: AsyncSession, *, for_update: bool = False) -> int:
    """가격은 `app_config` 한 곳에만 있다. 행이 없거나 값이 틀리면 팔지 않는다.

    코드가 대신 값을 정해 주면, 행이 사라진 것을 아무도 모른 채 그 값으로 계속 받게 된다.
    """
    try:
        return await app_settings.read_in_transaction(
            db, app_settings.SPECIAL_CLIP_PRICE, for_update=for_update
        )
    except app_settings.AppSettingError as exc:
        raise SpecialClipCommerceError(
            "SPECIAL_CLIP_PRICE_UNAVAILABLE", "특별행동 가격 설정을 확인해 주세요."
        ) from exc


async def private_action_price(db: AsyncSession, *, for_update: bool = False) -> int:
    """private 특별행동 한 편의 가격(`price.private_action_cost`, 2026-10-21).

    행이 없거나 값이 틀리면 팔지 않는다 — `special_clip_price` 와 같은 이유다.
    """
    try:
        return await app_settings.read_in_transaction(
            db, app_settings.PRIVATE_ACTION_COST, for_update=for_update
        )
    except app_settings.AppSettingError as exc:
        raise SpecialClipCommerceError(
            "SPECIAL_CLIP_PRICE_UNAVAILABLE", "특별행동 가격 설정을 확인해 주세요."
        ) from exc


async def private_action_price_or_none(db: AsyncSession) -> int | None:
    """목록용. 가격을 못 읽으면 None 으로 그린다(잠금은 그대로, 구매가 409 로 거절한다)."""
    try:
        return await private_action_price(db)
    except SpecialClipCommerceError:
        return None


async def member_special_clip_entitlements(
    db: AsyncSession,
    *,
    member_id: int | None,
    clip_ids: list[int],
    action_ids: list[int],
) -> tuple[set[int], set[int]]:
    """이 사람이 틀 수 있는 유료 특별행동 (clip id, action id).

    해외 접속자 무료(`services.pricing`)면 산 기록과 상관없이 전부다(비로그인 포함). 이때도
    영구 소장 행은 만들지 않는다 — 스위치를 끄면 다시 잠긴다.
    """
    if not clip_ids and not action_ids:
        return set(), set()
    if await viewer_pays_nothing(db):
        return set(clip_ids), set(action_ids)
    if member_id is None:
        return set(), set()
    predicates = []
    if clip_ids:
        predicates.append(
            MemberSpecialClipEntitlement.character_clip_id.in_(clip_ids)
        )
    if action_ids:
        predicates.append(
            MemberSpecialClipEntitlement.character_action_id.in_(action_ids)
        )
    rows = await db.execute(
        select(
            MemberSpecialClipEntitlement.character_clip_id,
            MemberSpecialClipEntitlement.character_action_id,
        ).where(
            MemberSpecialClipEntitlement.party_id == member_id,
            or_(*predicates),
        )
    )
    owned_clips: set[int] = set()
    owned_actions: set[int] = set()
    for clip_id, action_id in rows.all():
        if clip_id is not None:
            owned_clips.add(clip_id)
        if action_id is not None:
            owned_actions.add(action_id)
    return owned_clips, owned_actions


async def special_clip_storage_key(
    db: AsyncSession, *, asset: SpecialClipAsset
) -> str | None:
    model = CharacterClip if asset.kind == "clip" else CharacterAction
    return await db.scalar(
        select(FileStore.key)
        .join(model, model.media_id == FileStore.media_id)
        .where(model.id == asset.id, FileStore.variant_type == "original")
    )


def _asset_predicate(asset: SpecialClipAsset):
    if asset.kind == "clip":
        return MemberSpecialClipEntitlement.character_clip_id == asset.id
    return MemberSpecialClipEntitlement.character_action_id == asset.id


async def purchase_special_clip(
    db: AsyncSession,
    *,
    member_id: int,
    character_id: int,
    asset_ref: str,
    idempotency_key: str,
    expected_credit_price: int,
    now: datetime | None = None,
) -> SpecialClipPurchaseResult:
    """한 transaction에서 크레딧 차감과 영상 영구 권한을 함께 만든다."""
    moment = now or datetime.now(timezone.utc)
    wallet = await _locked_user_credit(db, member_id)

    replay = await db.scalar(
        select(MemberSpecialClipEntitlement)
        .where(
            MemberSpecialClipEntitlement.party_id == member_id,
            MemberSpecialClipEntitlement.idempotency_key == idempotency_key,
        )
        .with_for_update()
    )
    asset = await get_special_clip_asset(
        db,
        character_id=character_id,
        asset_ref=asset_ref,
        for_update=True,
    )
    if asset is None:
        raise SpecialClipCommerceError(
            "SPECIAL_CLIP_NOT_FOUND", "특별행동 영상을 찾을 수 없습니다."
        )
    if replay is not None:
        replay_ref = (
            f"clip:{replay.character_clip_id}"
            if replay.character_clip_id is not None
            else f"action:{replay.character_action_id}"
        )
        if replay_ref != asset.ref:
            raise SpecialClipCommerceError(
                "IDEMPOTENCY_KEY_REUSED",
                "같은 Idempotency-Key를 다른 특별행동에 사용할 수 없습니다.",
            )
        return SpecialClipPurchaseResult(replay, wallet, asset, True)

    existing = await db.scalar(
        select(MemberSpecialClipEntitlement)
        .where(
            MemberSpecialClipEntitlement.party_id == member_id,
            _asset_predicate(asset),
        )
        .with_for_update()
    )
    if existing is not None:
        return SpecialClipPurchaseResult(existing, wallet, asset, True)
    if asset.action_category != "private":
        # 여자친구에게 private 가 아닌 탭은 access_tier 와 무관하게 이미 열려 있다(2026-10-21).
        # 살 것이 없으니 차감도 소장 기록도 없이 성공으로 답한다(`entitlement_id=0`).
        return SpecialClipPurchaseResult(None, wallet, asset, False)
    if await viewer_pays_nothing(db):
        # 해외 접속자 무료: 차감도 소장 기록도 없이 연다. 목록은
        # `member_special_clip_entitlements` 가 같은 판정으로 이미 열어 준다.
        return SpecialClipPurchaseResult(None, wallet, asset, False)
    # private 는 access_tier 와 무관하게 유료다. 웹에서도 돈을 받는다(`special_clip_is_free`).
    price = await private_action_price(db, for_update=True)
    if asset.kind == "action":
        # 행동마다 가격을 정할 수 있다(운영 API). 목록에 보인 값과 같은 규칙이어야 한다.
        own = await db.scalar(
            select(CharacterAction.credit_price).where(CharacterAction.id == asset.id)
        )
        if own:
            price = own
    if expected_credit_price != price:
        raise SpecialClipCommerceError(
            "PRICE_CHANGED",
            "특별행동 가격이 변경되었습니다.",
            credit_price=price,
        )

    history, spent_paid, spent_free = await spend_credits(
        db,
        member_id=member_id,
        amount=price,
        reason=f"특별행동 해금: {asset.label}",
        reference_type="special_clip_entitlement",
        idempotency_key=f"special-clip:{idempotency_key}",
        now=moment,
    )
    entitlement = MemberSpecialClipEntitlement(
        party_id=member_id,
        character_clip_id=asset.id if asset.kind == "clip" else None,
        character_action_id=asset.id if asset.kind == "action" else None,
        credit_history_id=history.id,
        idempotency_key=idempotency_key,
        credit_price=price,
        spent_paid_credit=spent_paid,
        spent_free_credit=spent_free,
        granted_at=moment,
    )
    db.add(entitlement)
    await db.flush()
    history.reference_id = entitlement.id
    await db.flush()
    return SpecialClipPurchaseResult(entitlement, wallet, asset, False)
