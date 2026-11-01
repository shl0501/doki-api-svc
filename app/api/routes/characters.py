import logging
import random

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import (
    get_member_id_allow_dev,
    get_optional_member_id,
    get_required_member_id,
)
from app.api.content_access import require_character
from app.config import get_settings
from app.api.content_locale import resolve_content_locale
from app.api.schemas.action import (
    CharacterActionItem,
    CharacterActionListResponse,
    SpecialClipPurchaseRequest,
    SpecialClipPurchaseResponse,
)
from app.api.schemas.call_video import CallVideosResponse
from app.api.schemas.character import CallStageOption, CharacterProfileResponse, ProfileTmiItem
from app.api.schemas.chapter import ChapterItem, CharacterChaptersResponse
from app.api.schemas.character_list import (
    CharacterCard,
    ALL_CATEGORY_LABELS,
    CharacterCategoryItem,
    CharacterCategoryListResponse,
    CharacterListResponse,
)
from app.services.pricing import viewer_pays_nothing
from app.services.character.relationship import (
    GIRLFRIEND_STAGE,
    get_affinity_gauge,
    get_stage,
)
from app.services.character.stage_access import cap_to_open_stage, open_stage_numbers
from app.api.schemas.clip import CallClipsResponse
from app.api.schemas.conversation import (
    FollowupPickRequest,
    FollowupPickResponse,
    PlaybackClip,
)
from app.db.session import get_db
from app.models.character.character_clip import ClipStage
from app.models.character.character_clip import ClipPlayType
from app.models.character.character import Character
from app.services import storage
from app.services.character import action as action_service
from app.services.character import stage_catalog as stage_catalog_service
from app.services.character import clip as clip_service
from app.services.character import photo as photo_service
from app.services.character import get_character_profile, list_characters
from app.services.character.category import active_categories
from app.services import app_settings
from app.services.character.ranking import rank_characters
from app.services.character.chat_svc import call_languages
from app.services.character import video as video_service
from app.services.character.availability import (
    call_enabled_for_client,
    client_lists_all_characters,
)
from app.services.character import clip_taxonomy
from app.services.conversation import service as conversation_service
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.chatting_history import ChattingHistory
from app.services.chat_stream.ledger import ChatStreamLedger
from app.services.chat_stream.retrieval import hydrate_history
from datetime import datetime

from sqlalchemy import func, or_, select
from app.models.member.content_locale import ContentLocale
from app.services.character import clip_picker
from app.services.character.clip_picker import pick_clip
from app.services.observability import events

#: 클립 선택 판단을 모아 보는 채널(dokilabs.ai). clip_picker 와 같은 곳에 남긴다.
_decision = logging.getLogger("dokilabs.ai")
from app.services.common.cursor import decode_cursor
from app.services.content_access import (
    ContentAccessDenied,
    app_hidden_special_action_media_ids,
    audience_lock_reason,
    require_audience_access,
    ios_private_actions_enabled,
    special_action_hidden_from_client,
    adult_lock_reason,
    viewer_lists_adult_items,
)
from app.services.credit.ledger import InsufficientCredit
from app.services.credit.photo_unlock import PhotoUnlockError, unlock_photo
from app.services.character.action_category import resolve_action_category
from app.services.web_free import WebDailyLimitError, special_clip_is_free
from app.services.credit.special_clip import (
    SpecialClipCommerceError,
    get_special_clip_asset,
    member_special_clip_entitlements,
    private_action_price_or_none,
    purchase_special_clip,
    special_clip_price,
    special_clip_storage_key,
)
from app.api.content_access import access_denied

router = APIRouter(prefix="/api/v1", tags=["characters"])


def _clip_context_user_message(value: str) -> str:
    """영상 판독에서만 짧은 초성 표현의 뜻을 보충한다.

    원문 저장이나 캐릭터 답변에는 손대지 않는다. 의미가 하나로 고정된 표현만
    확장해 모델이 `none`으로 놓치지 않게 한다.
    """
    stripped = value.strip()
    return "ㄷㅊ (닥쳐)" if stripped == "ㄷㅊ" else stripped


@router.get("/characters/search", response_model=CharacterListResponse)
async def search_characters(
    q: Annotated[str, Query(min_length=1, max_length=100)],
    locale: ContentLocale | None = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    db: AsyncSession = Depends(get_db),
    member_id: int | None = Depends(get_optional_member_id),
):
    cursor_id = decode_cursor(cursor)["id"] if cursor else None
    content_locale = await resolve_content_locale(db, locale, member_id)
    adult = await viewer_lists_adult_items(db)
    rows, next_cursor = await list_characters(
        db,
        query=q,
        locale=content_locale,
        cursor_id=cursor_id,
        limit=limit,
        adult=adult,
        web=await client_lists_all_characters(db),
    )
    return CharacterListResponse(
        characters=await CharacterCard.from_models(
            db, rows, member_id, locale=content_locale,
            adult_lock_reason=await adult_lock_reason(db, member_id) if adult else None,
        ),
        next_cursor=next_cursor,
    )


@router.get("/characters/categories", response_model=CharacterCategoryListResponse)
async def list_character_categories(
    locale: ContentLocale | None = None,
    db: AsyncSession = Depends(get_db),
    member_id: int | None = Depends(get_optional_member_id),
):
    """홈 '캐릭터 소개' 밑 칩. 켜진 것만 순서대로. '전체'는 앱이 맨 앞에 붙인다."""
    content_locale = await resolve_content_locale(db, locale, member_id)
    return CharacterCategoryListResponse(
        all_label=ALL_CATEGORY_LABELS.get(content_locale, ALL_CATEGORY_LABELS["ko"]),
        categories=[
            CharacterCategoryItem(key=c.key, label=c.label(content_locale))
            for c in await active_categories(db)
        ]
    )


@router.get("/characters", response_model=CharacterListResponse)
async def list_all_characters(
    locale: ContentLocale | None = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    #: 칩 key(`GET /characters/categories`). 없으면 전체.
    category: Annotated[str | None, Query(max_length=50)] = None,
    #: 홈 정렬. 없으면 예전 순서(id 오름차순) — 옛 앱·웹은 보내지 않는다.
    #: `popular` 는 이번 주 순위(`home.ranking_enabled` 가 켜져 있을 때), `new` 는 나중에 들어온 순.
    sort: Literal["popular", "new"] | None = None,
    db: AsyncSession = Depends(get_db),
    member_id: int | None = Depends(get_optional_member_id),
):
    cursor_id = decode_cursor(cursor)["id"] if cursor else None
    content_locale = await resolve_content_locale(db, locale, member_id)
    adult = await viewer_lists_adult_items(db)
    ranked = sort == "popular" and await _ranking_enabled(db)
    if ranked:
        # 순위는 목록 전체를 보고 매기므로 한 장(최대 RANKED_MAX)으로 준다. 커서는 없다.
        rows, next_cursor = await list_characters(
            db, cursor_id=None, limit=RANKED_MAX, adult=adult,
            web=await client_lists_all_characters(db), category=category,
        )
        rows = rows[:RANKED_MAX]
        next_cursor = None
        rows, ranks = await rank_characters(db, rows)
    else:
        rows, next_cursor = await list_characters(
            db,
            cursor_id=cursor_id,
            limit=limit,
            adult=adult,
            web=await client_lists_all_characters(db),
            category=category,
            newest_first=sort == "new",
        )
        ranks = {}
    cards = await CharacterCard.from_models(
        db, rows, member_id, locale=content_locale,
        adult_lock_reason=await adult_lock_reason(db, member_id) if adult else None,
    )
    for card in cards:
        if card.id in ranks:
            card.rank = ranks[card.id].rank
            card.rank_change = ranks[card.id].change
    return CharacterListResponse(characters=cards, next_cursor=next_cursor)


#: 순위 목록 한 장의 최대 캐릭터 수.
RANKED_MAX = 50


async def _ranking_enabled(db: AsyncSession) -> bool:
    """순위 스위치. 행이 없거나 값이 틀리면 꺼짐 — 스위치 하나로 홈 목록이 막히면 안 된다."""
    try:
        return await app_settings.get(db, app_settings.HOME_RANKING_ENABLED)
    except app_settings.AppSettingError:
        return False


@router.get("/characters/{character_id}/call-videos", response_model=CallVideosResponse)
async def character_call_videos(
    character_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int | None = Depends(get_optional_member_id),
):
    """통화 재생용 영상을 play_type별(idle 무드 풀·speaking·reaction)로 반환."""
    await require_character(db, character_id=character_id, member_id=member_id)
    data = await video_service.call_videos(db, character_id)
    return CallVideosResponse(**data)


@router.get(
    "/characters/{character_id}/chapters", response_model=CharacterChaptersResponse
)
async def character_stages(
    character_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int | None = Depends(get_optional_member_id),
):
    character = await require_character(db, character_id=character_id, member_id=member_id)
    if not character.is_active and not await client_lists_all_characters(db):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="캐릭터를 찾을 수 없습니다.",
        )
    rows = await stage_catalog_service.list_stages(db, character_id)
    return CharacterChaptersResponse(
        character_id=character_id,
        chapters=[
            ChapterItem.model_validate(row) for row in rows if row.title is not None
        ],
    )


@router.get("/characters/{character_id}/call-clips", response_model=CallClipsResponse)
async def character_call_clips(
    character_id: int,
    stage: int = Query(ClipStage.DEFAULT, ge=ClipStage.MIN, le=ClipStage.MAX),
    db: AsyncSession = Depends(get_db),
    member_id: int | None = Depends(get_optional_member_id),
):
    """통화 재생용 클립을 재생 역할별로 반환(idle 무드 풀·speaking·reaction·followup·action).

    character_clip 자산 구조를 쓰는 신규 경로다(ADR-0014). live 상태·활성 슬롯만 노출한다.

    stage는 이 사용자가 이 캐릭터와 어디까지 올라갔는지다(ADR-0015). 단계마다 의상·장소가
    통째로 다른 세트를 한 벌씩 두므로 한 통화는 한 단계의 세트만 튼다. 요청한 단계의 세트가
    아직 없으면 아래 단계로 내려가고, 실제로 고른 단계를 응답의 stage로 돌려준다.

    요청 단계가 이 회원에게 아직 열리지 않았으면 열린 가장 높은 단계로 내린다(ADR-0016 §3).
    비로그인은 첫 단계만 열려 있다.
    """
    await require_character(db, character_id=character_id, member_id=member_id)
    stage = await cap_to_open_stage(
        db, member_id=member_id, character_id=character_id, stage=stage
    )
    data = await clip_service.call_clips(db, character_id, stage=stage)
    return CallClipsResponse(**data)


@router.get("/characters/{character_id}/actions", response_model=CharacterActionListResponse)
async def character_actions(
    character_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int | None = Depends(get_optional_member_id),
):
    """캐릭터 고유 행동(유저 클릭 발동). 활성 행동만 순서대로 반환(ADR-0013)."""
    await require_character(db, character_id=character_id, member_id=member_id)
    rows = await action_service.list_actions(db, character_id, active_only=True)
    # iOS 에는 성인·스페셜(private) 행동을 잠금으로도 보내지 않는다(App Store 심사).
    # 웹·안드로이드는 그대로 받는다. 스페셜은 `ios.private_actions_enabled` 로 iOS 에도 켤 수 있다.
    ios_private = await ios_private_actions_enabled(db)
    rows = [
        (action, key)
        for action, key in rows
        if not special_action_hidden_from_client(
            action.audience_rating, action.action_category, ios_private_allowed=ios_private
        )
    ]
    # iOS 에서 숨긴 영상 파일의 행동도 뺀다(웹·안드로이드는 그대로).
    hidden_files = await app_hidden_special_action_media_ids(
        db, [action.media_id for action, _ in rows]
    )
    rows = [(action, key) for action, key in rows if action.media_id not in hidden_files]
    _, owned_actions = await member_special_clip_entitlements(
        db,
        member_id=member_id,
        clip_ids=[],
        action_ids=[action.id for action, _ in rows],
    )
    # 해외 접속자 무료면 위 소장 목록이 이미 전부 열려 있고, 가격은 0 으로 낸다.
    # 웹은 private 가 아닌 유료 행동을 0 으로 낸다 — 잠금은 그대로다(무료로 "구매"하면 열린다).
    free = await viewer_pays_nothing(db)
    price = (
        await special_clip_price(db)
        if not free and any(action.access_tier == "paid" for action, _ in rows)
        else None
    )
    items = []
    for action, key in rows:
        owned = action.access_tier != "paid" or action.id in owned_actions
        reason = await audience_lock_reason(
            db, audience_rating=action.audience_rating, member_id=member_id
        )
        if reason is None and not owned:
            reason = "purchase_required"
        items.append(
            CharacterActionItem(
                id=action.id,
                label=action.label,
                icon=action.icon,
                description=action.description,
                sort_order=action.sort_order,
                is_active=action.is_active,
                url=None if reason else storage.media_url(key),
                asset_ref=f"action:{action.id}",
                category=resolve_action_category(action.action_category),
                access_tier=action.access_tier,
                audience_rating=action.audience_rating,
                action_category=resolve_action_category(action.action_category),
                locked=reason is not None,
                lock_reason=reason,
                owned=owned,
                credit_price=(
                    (
                        0
                        if free
                        or special_clip_is_free(
                            resolve_action_category(action.action_category)
                        )
                        else (action.credit_price or price)
                    )
                    if action.access_tier == "paid"
                    else None
                ),
            )
        )
    # 옛 행동 목록은 여자친구 잠금을 걸지 않는다(특별행동 시트는 `/special-clips`). 단계만 알린다.
    girlfriend = (
        await get_stage(db, member_id=member_id, character_id=character_id)
    ) >= GIRLFRIEND_STAGE
    return CharacterActionListResponse(
        character_id=character_id, actions=items, count=len(items), girlfriend=girlfriend
    )


@router.get("/characters/{character_id}", response_model=CharacterProfileResponse)
async def get_character(
    character_id: int,
    locale: ContentLocale | None = Query(
        None, description="콘텐츠 언어. 없으면 회원의 계정 언어, 비로그인이면 ko"
    ),
    db: AsyncSession = Depends(get_db),
    member_id: int | None = Depends(get_optional_member_id),
):
    await require_character(db, character_id=character_id, member_id=member_id)
    # 신상과 만남 전 이야기는 캐릭터가 쓰는 언어를 따른다 — 통화·채팅과 같은 축이다.
    # 계정 선택(`preferred_locale`)에서 콘텐츠 코드를 도출하며 쿼리가 있으면 이번 조회만 바꾼다.
    content_locale = await resolve_content_locale(db, locale, member_id)
    result = await get_character_profile(db, character_id, member_id, locale=content_locale)
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="캐릭터를 찾을 수 없습니다.",
        )
    stage = await get_stage(db, member_id=member_id, character_id=character_id)
    affinity = await get_affinity_gauge(
        db, member_id=member_id, character_id=character_id
    )

    # 잠금은 진행으로 정한다. 통화 클립 조회의 단계 상한과 같은 판정이다.
    opened = open_stage_numbers({o["index"]: o["mode"] for o in result.stage_options}, stage)
    stages = [
        CallStageOption(
            index=o["index"],
            label=o["label"],
            kind="bonus" if o["mode"] == "FREE_CHAT" else "relationship",
            unlocked=o["index"] in opened,
            preview_url=result.stage_preview_urls.get(str(o["index"])),
            photo_url=result.stage_photo_urls.get(str(o["index"])),
            story=o.get("story"),
            intro=o.get("intro") or [],
            intro_panels=o.get("intro_panels") or [],
        )
        for o in result.stage_options
    ]

    card = result.card
    # TMI 는 관계가 오른 만큼만 문장을 준다. 잠긴 줄은 자리만 보여 준다.
    tmi_items = [
        ProfileTmiItem(
            reveal_stage=int(item.get("reveal_stage", 0)),
            locked=stage < int(item.get("reveal_stage", 0)),
            text=None if stage < int(item.get("reveal_stage", 0)) else item.get("text"),
        )
        for item in (card["tmi_items"] or [])
    ]

    return CharacterProfileResponse(
        id=result.character.id,
        name=card["name"],
        tagline=card["tagline"],
        handle=result.character.handle,
        gender=result.character.gender,
        age=result.character.age,
        description=card["description"],
        job=card["job"],
        height=result.character.height,
        hobby=card["hobby"],
        likes=card["likes"],
        tmi=card["tmi"],
        mbti=card["mbti"],
        favorite_foods=card["favorite_foods"],
        favorite_drink=card["favorite_drink"],
        dislikes=card["dislikes"],
        ideal_date=card["ideal_date"],
        everyday_habit=card["everyday_habit"],
        tmi_items=tmi_items,
        tags=card["tags"] or [],
        content_locale=content_locale,
        audience_rating=result.character.audience_rating,
        gallery_count=result.gallery_count,
        is_following=result.is_following,
        profile_photo_url=result.profile_photo_url,
        profile_video_url=result.profile_video_url,
        stage_preview_urls=result.stage_preview_urls,
        available_stages=[o.index for o in stages if o.unlocked],
        stage_success_urls=result.stage_success_urls,
        stage_fail_urls=result.stage_fail_urls,
        stage_photo_urls=result.stage_photo_urls,
        call_enabled=call_enabled_for_client(
            result.character, web_rules=await client_lists_all_characters(db)
        ),
        call_locales=(
            await call_languages(
                db,
                character_id=result.character.id,
                character_uid=result.character.character_uid,
                member_id=member_id,
            )
            if result.character.chat_enabled
            else None
        ),
        stage=stage,
        stages=stages,
        # 앱이 그리는 게이지 하나. 지나온 챕터 목표 합 + 이번 챕터 점수다. 비로그인이면
        # 빈 사전 — 앱은 그때 게이지를 그리지 않는다.
        affinity=affinity,
    )


@router.get("/characters/{character_id}/photos")
async def character_chat_photos(
    character_id: int,
    scenario: str | None = None,
    member_id: int | None = Depends(get_optional_member_id),
    db: AsyncSession = Depends(get_db),
):
    """채팅에서 보낼 수 있는 사진 목록.

    유료 사진 중 아직 해금하지 않은 것은 locked=true 로 내려가고 url 이 비어 있다. URL 을
    주고 나서 클라이언트가 가리는 방식은 네트워크 탭에서 그냥 보이므로 아예 주지 않는다.
    """
    await require_character(db, character_id=character_id, member_id=member_id)
    return await photo_service.chat_photos(
        db, character_id, member_id=member_id, scenario=scenario
    )


@router.post("/characters/{character_id}/photos/{photo_id}/unlock")
async def unlock_chat_photo(
    character_id: int,
    photo_id: int,
    payload: SpecialClipPurchaseRequest,
    idempotency_key: Annotated[
        str, Header(alias="Idempotency-Key", min_length=8, max_length=64)
    ],
    member_id: int = Depends(get_required_member_id),
    db: AsyncSession = Depends(get_db),
):
    """크레딧으로 유료 사진 1장을 해금한다.

    이미 푼 사진이면 크레딧을 더 쓰지 않고 그대로 돌려준다. 가격은 사진의
    `unlock_cost` 이고, 요청의 `expected_credit_price` 가 그와 다르면 화면이 옛 가격을
    보여 준 것이므로 거절한다.

    웹은 0 크레딧으로 풀고(요청도 0), 하루 상한을 넘으면 429
    `DAILY_FREE_UNLOCK_LIMIT_REACHED`(`kind: "photo"`)다(`services.web_free`).
    """
    await require_character(db, character_id=character_id, member_id=member_id)
    try:
        result = await unlock_photo(
            db,
            member_id=member_id,
            photo_id=photo_id,
            character_id=character_id,
            idempotency_key=idempotency_key,
            expected_credit_price=payload.expected_credit_price,
        )
        photo = await photo_service.get_photo(db, photo_id)
        url = await photo_service.photo_url(db, photo)
        await db.commit()
    except InsufficientCredit as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail={
                "code": "INSUFFICIENT_CREDIT",
                "message": "크레딧이 부족합니다.",
                "required": exc.required,
                "available": exc.available,
            },
        ) from exc
    except WebDailyLimitError as exc:
        # 웹 무료 해금의 하루 상한(429) 또는 상한 설정 누락(503).
        await db.rollback()
        raise exc.http_error() from exc
    except PhotoUnlockError as exc:
        await db.rollback()
        status_code = (
            status.HTTP_404_NOT_FOUND
            if exc.code == "PHOTO_NOT_FOUND"
            else status.HTTP_409_CONFLICT
        )
        raise HTTPException(
            status_code=status_code,
            detail={"code": exc.code, "message": exc.message, **exc.context},
        ) from exc

    wallet = result.wallet
    return {
        "photo_id": photo.id,
        "photo_key": photo.photo_key,
        "already_unlocked": result.already_unlocked,
        "spent_credit": result.spent_credit,
        "spent_paid_credit": result.spent_paid_credit,
        "spent_free_credit": result.spent_free_credit,
        "balance": wallet.total_credit,
        "paid_credit": wallet.paid_credit,
        "free_credit": wallet.free_credit,
        "url": url,
    }


async def _current_run_started_at(
    db: AsyncSession, member_id: int, character_id: int
) -> datetime | None:
    """지금 진행 중인 판이 시작된 시각. 판을 모르면 None.

    클립 선택이 지난 통화를 넘겨다보지 않게 하는 경계다. 판(run)은 chat-svc 가
    소유하고 우리는 `chat_stream_turn` 에 그 id 를 적어 두므로, 마지막 run 의 첫 턴
    시각이 곧 이번 통화의 시작이다.

    None 이면 경계를 두지 않는다. 스트림 턴이 하나도 없는 방(은퇴한 비스트림 `POST /messages`
    턴만 남은 방 포함)에는 판이 없고, 그때는 방 전체를 본다 — 없는 경계를 지어내는 것보다 낫다.
    """
    run_id = await ChatStreamLedger.latest_run_id(
        db, member_id=member_id, character_id=character_id
    )
    if not run_id:
        return None
    return await db.scalar(
        select(func.min(ChatStreamTurn.created_at)).where(
            ChatStreamTurn.chat_svc_run_id == run_id
        )
    )


@router.post("/characters/{character_id}/followup-clip")
async def pick_followup_clip(
    character_id: int,
    body: FollowupPickRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
) -> FollowupPickResponse:
    """캐릭터가 방금 한 말에 맞는 클립을 고른다.

    후보는 분류(clip_taxonomy)에서 **emotion 으로 검증된 클립 전부**다. 슬롯이
    reaction 이든 followup 이든 상관없다 — 그 구분은 예전 재생 구조의 흔적이고,
    지금 기준은 "감정 표현인가, 지정 행동인가"뿐이다. 무드로 후보를 좁히지도
    않는다: 화난 클립은 mood=bad 라서 좁히는 순간 후보에서 사라진다.

    턴마다 바깥 LLM 을 부르므로 토큰(게스트 포함)이 있어야 한다. 앱 셋은 통화 중에만
    부르고 그때는 늘 토큰이 있다.

    모델이 "딱 맞는 게 없다"고 하면(none) **아무것도 돌려주지 않는다.** 예전에는
    말하기 클립을 기본 연출로 줬는데, 대기 영상 위에 또 말하는 몸이 겹쳐 뜨는
    셈이라 어색했다. 감정이 안 잡히는 평범한 말은 그냥 가만히 있는 게 낫다.
    """
    await require_character(db, character_id=character_id, member_id=member_id)
    # 화면이 고른 단계가 정본이다. 안 주면 그때만 회원 단계로 추측한다.
    # 어느 쪽이든 이 회원에게 열린 단계 위로는 주지 않는다.
    stage = body.stage or max(
        await get_stage(db, member_id=member_id, character_id=character_id),
        ClipStage.DEFAULT,
    )
    stage = await cap_to_open_stage(
        db, member_id=member_id, character_id=character_id, stage=stage
    )
    data = await clip_service.call_clips(db, character_id, stage=stage)

    pool: list[dict] = []
    seen: set[str] = set()
    for c in [*data["reaction"], *data["followup"], *data["action"]]:
        key = c["clip_key"]
        if key in seen or clip_taxonomy.clip_mode(key, c.get("pick_role")) != "emotion":
            continue
        seen.add(key)
        pool.append({**c, "use_when": clip_taxonomy.clip_use_when(key, c.get("use_when"))})

    # 맥락은 **유저의 직전 한 마디 + 캐릭터가 방금 한 말** 두 줄이면 된다.
    #
    # 예전에는 최근 10줄을 DB 에서 읽었다. 실측(36케이스)에서 두 줄만 줘도 수용률이
    # 89% 로 10줄과 같았다 — 같은 "괜찮아요" 를 가르는 건 바로 앞의 한 마디지 열 줄
    # 전의 이야기가 아니었다. 캐릭터 말만 주면 76점으로 떨어지므로 유저 말은 있어야 한다.
    #
    # 앱이 안 실어 보내는 옛 버전이면 예전처럼 DB 에서 읽는다.
    lines: list[str] = []
    if body.user_message.strip():
        lines.append(f"유저: {_clip_context_user_message(body.user_message)}")
    else:
        room = await conversation_service._room_for(db, member_id, character_id)
        if room is not None:
            # **이번 판의 이력만 본다.** `chatting_history` 는 방 단위로 쌓여서 지난
            # 통화까지 들어 있는데, 판이 바뀌면 관계도 상황도 새로 시작한다. 지난 판
            # 열 줄을 보고 몸짓을 고르면 "안녕하세요" 에 지난 판의 웃던 분위기가
            # 얹힌다 — 실제로 첫 인사에 `laugh_good` 이 뽑혔다.
            since = await _current_run_started_at(db, member_id, character_id)
            stmt = select(ChattingHistory).where(
                ChattingHistory.chatting_room_id == room.id,
                ChattingHistory.sender_type.in_(("user", "character")),
                or_(
                    ChattingHistory.content.is_not(None),
                    ChattingHistory.chat_stream_turn_id.is_not(None),
                ),
            )
            if since is not None:
                stmt = stmt.where(ChattingHistory.created_at >= since)
            rows = (
                await db.execute(
                    stmt.order_by(ChattingHistory.created_at.desc()).limit(10)
                )
            ).scalars().all()
            if any(row.chat_stream_turn_id is not None for row in rows):
                session_factory = async_sessionmaker(db.bind, expire_on_commit=False)
                await db.commit()
                rows = await hydrate_history(
                    session_factory, rows, member_id=member_id
                )
            for h in reversed(rows):
                who = "유저" if h.sender_type == "user" else "캐릭터"
                lines.append(f"{who}: {h.content}")
    lines.append(f"캐릭터가 방금 한 말: {body.reply_text}")

    # 맥락이 어디서 왔는지 남긴다. 앱이 실어 보내면 app, 옛 버전이라 DB 를 읽었으면 db.
    # 구버전 클라이언트가 아직 DB 경로로 도는지 이걸로만 알 수 있다.
    _decision.info(
        "ai.clip_pick.context source=%s lines=%d",
        "app" if body.user_message.strip() else ("db" if len(lines) > 1 else "none"),
        len(lines),
    )

    # 후보를 미리 깎지 않는다. 모델은 전부 보고 상위 3개를 점수와 함께 돌려주고,
    # 반복 회피는 그 순위 위에서 규칙이 판단한다 — 1위가 압도적이면 반복도 허용한다.
    # All context is detached now; release the checkout before provider admission.
    await db.commit()
    clip_picker.last_trace.set(None)
    chosen = await pick_clip(
        pool,
        role="followup",
        context="\n".join(lines),
        rng=random.Random(),
        allow_none=True,
        recent=clip_picker.recent_picks(member_id, character_id),
        banned=clip_picker.repeat_banned(member_id, character_id),
    )
    clip_picker.note_pick(member_id, character_id, (chosen or {}).get("clip_key"))

    # 무엇이 실제로 화면에 나갔는지 남긴다.
    #
    # 지금까지는 로그 줄로만 흘러가 컨테이너를 재시작하면 사라졌고, 그나마도
    # 모델이 제출한 순위만 찍혀서 규칙 계층이 최종적으로 무엇을 골랐는지는
    # 알 수 없었다. 어떤 단계의 어떤 클립이 실제로 쓰이는지 세려면 이게 있어야 한다.
    # 기록은 큐에 던지고 즉시 반환한다 — 통화를 붙잡지 않는다.
    events.record(
        "clip.pick",
        member_id=member_id,
        character_id=character_id,
        detail={
            "stage": stage,
            "clip_key": (chosen or {}).get("clip_key") or "none",
            "kind": "emotion" if chosen is not None else "none",
            "mood": (chosen or {}).get("mood"),
        },
    )

    # dev 에서는 판단 근거를 응답에 싣는다 — 브라우저 네트워크 탭에서 어떤 모델이 어떤
    # 확률로 골랐는지 바로 본다. 운영에는 싣지 않는다(내부 판단을 앱에 드러낼 이유가 없다).
    pick_debug = clip_picker.last_trace.get() if get_settings().app_env != "prod" else None

    if chosen is not None:
        return FollowupPickResponse(
            clip=PlaybackClip(**{k: chosen.get(k) for k in ("clip_key", "url", "reverse_url", "title", "mood")}),
            kind="emotion",
            mood=chosen.get("mood"),
            pick_debug=pick_debug,
        )

    # 감정이 안 잡히는 평범한 말 — 행동 없이 둔다. 앱은 빈 응답이면 대기 영상을
    # 그대로 이어 간다.
    return FollowupPickResponse(clip=None, kind="none", mood=None, pick_debug=pick_debug)


@router.get("/characters/{character_id}/special-clips")
async def special_clips(
    character_id: int,
    stage: int | None = Query(default=None, ge=1),
    db: AsyncSession = Depends(get_db),
    member_id: int | None = Depends(get_optional_member_id),
) -> CharacterActionListResponse:
    """행동 시트에 띄울 **특별 지정 클립**.

    자동 감정 선택에서 제외된 것들(애교·포즈 계열 + 분류 안 된 전부)이 여기로
    모인다. 사용자가 눌러서 바로 트는 용도라, 기존 행동 시트 응답 모양 그대로
    돌려준다 — 앱은 주소만 바꾸면 된다.
    """
    await require_character(db, character_id=character_id, member_id=member_id)
    resolved = stage if stage is not None else max(
        await get_stage(db, member_id=member_id, character_id=character_id),
        ClipStage.DEFAULT,
    )
    # 요청 단계는 화면 값이다. 이 회원에게 열린 단계 위로는 주지 않는다(ADR-0016 §3).
    resolved = await cap_to_open_stage(
        db, member_id=member_id, character_id=character_id, stage=resolved
    )
    resolved = await clip_service.resolve_stage(db, character_id, resolved)
    clip_rows = await clip_service.list_clips(
        db, character_id, status="live", stage=resolved
    )
    # resolve_stage 는 **아무 클립이나** 있는 단계를 고른다. 그 단계에 감정 클립만 있고 특별행동이
    # 없으면 시트가 비었다(이하은 3단계). 특별행동이 있는 단계까지 아래로만 내려간다 — 아직 못 본
    # 단계의 행동을 미리 보여 주지 않도록 올라가지는 않는다.
    def _has_special(rows) -> bool:
        return any(
            clip_taxonomy.clip_mode(clip.clip_key, clip.pick_role) == "special" for clip, _ in rows
        )

    probe = resolved
    while not _has_special(clip_rows) and probe > ClipStage.MIN:
        probe -= 1
        lower_rows = await clip_service.list_clips(db, character_id, status="live", stage=probe)
        if _has_special(lower_rows):
            clip_rows = lower_rows
            break
    # iOS 에서 숨긴 파일의 클립·행동은 시트에서 뺀다(웹·안드로이드는 그대로).
    hidden_clip_files = await app_hidden_special_action_media_ids(
        db, [clip.media_id for clip, _ in clip_rows]
    )
    # 스페셜(private)은 `ios.private_actions_enabled` 가 켜지면 iOS 에도 보낸다(성인 등급은 계속 뺀다).
    ios_private = await ios_private_actions_enabled(db)
    clip_candidates = []
    seen: set[str] = set()
    for clip, file_store in clip_rows:
        key = clip.clip_key
        if key in seen or clip_taxonomy.clip_mode(key, clip.pick_role) != "special":
            continue
        if clip.media_id in hidden_clip_files:
            continue
        # iOS 에는 성인 클립·스페셜(private) 클립을 잠금으로도 보내지 않는다 — 목록에서 뺀다.
        # App Store 심사 대응. 웹·안드로이드는 잠금으로 받는다.
        if special_action_hidden_from_client(
            clip.audience_rating,
            resolve_action_category(clip.action_category, clip.clip_key),
            ios_private_allowed=ios_private,
        ):
            continue
        slots = [
            slot
            for slot in clip.slots
            if slot.is_active
            and slot.play_type
            in {ClipPlayType.FOLLOWUP, ClipPlayType.REACTION, ClipPlayType.ACTION}
        ]
        if not slots:
            continue
        seen.add(key)
        action_slot = next(
            (slot for slot in slots if slot.play_type == ClipPlayType.ACTION), slots[0]
        )
        clip_candidates.append((clip, file_store.key, action_slot))

    # stage가 없던 구 character_action도 특별행동 시트에 함께 싣는다. 이 자산은 모든
    # stage에서 쓸 수 있는 공용 행동이고, 음수 id로 신규 clip의 화면용 순번과 충돌을 피한다.
    legacy_rows = [
        (action, key)
        for action, key in await action_service.list_actions(
            db, character_id, active_only=True
        )
        if not special_action_hidden_from_client(
            action.audience_rating, action.action_category, ios_private_allowed=ios_private
        )
    ]
    hidden_action_files = await app_hidden_special_action_media_ids(
        db, [action.media_id for action, _ in legacy_rows]
    )
    legacy_rows = [
        (action, key) for action, key in legacy_rows if action.media_id not in hidden_action_files
    ]

    owned_clips, owned_actions = await member_special_clip_entitlements(
        db,
        member_id=member_id,
        clip_ids=[clip.id for clip, _, _ in clip_candidates],
        action_ids=[action.id for action, _ in legacy_rows],
    )
    # 잠금·가격 규칙(2026-10-21 대표 지시).
    # - 여자친구 전: 전부 잠근다(`girlfriend_required`). 원본 주소·가격을 보내지 않는다.
    # - 여자친구: private 가 아닌 탭은 access_tier 와 무관하게 무료로 열린다. 성인·본인인증·지역
    #   잠금은 그대로 먼저다.
    # - private 는 여자친구여도 한 편씩 산다(`price.private_action_cost`). 산 것은 계속 소장한다.
    #   해외 접속자 무료면 위 소장 목록이 이미 전부 열려 있고, 가격은 0 으로 낸다.
    girlfriend = (
        await get_stage(db, member_id=member_id, character_id=character_id)
    ) >= GIRLFRIEND_STAGE
    free = await viewer_pays_nothing(db)
    private_price: int | None = None
    if girlfriend:
        private_price = 0 if free else await private_action_price_or_none(db)
    items: list[CharacterActionItem] = []

    async def _gate(
        *, owned_entitlement: bool, category: str, audience_rating: str, own_price: int | None
    ) -> tuple[str | None, bool, int | None]:
        """(lock_reason, owned, credit_price)."""
        if not girlfriend:
            return "girlfriend_required", False, None
        reason = await audience_lock_reason(
            db, audience_rating=audience_rating, member_id=member_id
        )
        if category != "private":
            return reason, True, None
        price = 0 if free else (own_price or private_price)
        if reason is None and not owned_entitlement:
            reason = "purchase_required"
        return reason, owned_entitlement, price

    for clip, storage_key, slot in clip_candidates:
        category = resolve_action_category(clip.action_category, clip.clip_key)
        reason, owned, credit_price = await _gate(
            owned_entitlement=clip.id in owned_clips,
            category=category,
            audience_rating=clip.audience_rating,
            own_price=None,
        )
        items.append(
            CharacterActionItem(
                id=clip.id,
                label=clip.title or slot.label or clip.clip_key,
                icon=slot.icon,
                description=clip.description,
                url=None if reason else storage.media_url(storage_key),
                clip_key=clip.clip_key,
                asset_ref=f"clip:{clip.id}",
                category=category,
                access_tier=clip.access_tier,
                audience_rating=clip.audience_rating,
                action_category=category,
                locked=reason is not None,
                lock_reason=reason,
                owned=owned,
                credit_price=credit_price,
            )
        )

    for action, storage_key in legacy_rows:
        category = resolve_action_category(action.action_category)
        reason, owned, credit_price = await _gate(
            owned_entitlement=action.id in owned_actions,
            category=category,
            audience_rating=action.audience_rating,
            # 운영 API 가 행동마다 정한 가격이 있으면 그 값이다(구매도 같은 규칙).
            own_price=action.credit_price,
        )
        items.append(
            CharacterActionItem(
                id=-action.id,
                label=action.label,
                icon=action.icon,
                description=action.description,
                is_active=action.is_active,
                url=None if reason else storage.media_url(storage_key),
                clip_key=f"legacy__{action.id}",
                asset_ref=f"action:{action.id}",
                category=category,
                action_category=category,
                access_tier=action.access_tier,
                audience_rating=action.audience_rating,
                locked=reason is not None,
                lock_reason=reason,
                owned=owned,
                credit_price=credit_price,
            )
        )
    return CharacterActionListResponse(
        character_id=character_id,
        actions=items,
        count=len(items),
        girlfriend=girlfriend,
        locked_reason=None if girlfriend else "girlfriend_required",
    )


@router.post(
    "/characters/{character_id}/special-clips/{asset_ref}/purchase",
    response_model=SpecialClipPurchaseResponse,
)
async def purchase_special_action_clip(
    character_id: int,
    asset_ref: str,
    payload: SpecialClipPurchaseRequest,
    idempotency_key: Annotated[
        str, Header(alias="Idempotency-Key", min_length=8, max_length=64)
    ],
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
) -> SpecialClipPurchaseResponse:
    """크레딧으로 특별행동 한 편을 영구 해금한다.

    웹은 private 가 아닌 것을 0 크레딧으로 열고(요청도 0), 하루 상한을 넘으면 429
    `DAILY_FREE_UNLOCK_LIMIT_REACHED`(`kind: "special_clip"`)다. private 는 웹에서도 유료다.
    """
    await require_character(db, character_id=character_id, member_id=member_id)
    # 여자친구 전에는 특별행동을 하나도 열지 않는다(목록의 `girlfriend_required` 와 같은 판정).
    if await get_stage(db, member_id=member_id, character_id=character_id) < GIRLFRIEND_STAGE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail={"code": "GIRLFRIEND_REQUIRED"}
        )
    try:
        asset = await get_special_clip_asset(
            db, character_id=character_id, asset_ref=asset_ref
        )
        if asset is None:
            raise SpecialClipCommerceError(
                "SPECIAL_CLIP_NOT_FOUND", "특별행동 영상을 찾을 수 없습니다."
            )
        await require_audience_access(
            db, audience_rating=asset.audience_rating, member_id=member_id
        )
        result = await purchase_special_clip(
            db,
            member_id=member_id,
            character_id=character_id,
            asset_ref=asset_ref,
            idempotency_key=idempotency_key,
            expected_credit_price=payload.expected_credit_price,
        )
        storage_key = await special_clip_storage_key(db, asset=result.asset)
        if storage_key is None:
            raise SpecialClipCommerceError(
                "SPECIAL_CLIP_NOT_FOUND", "특별행동 영상 파일을 찾을 수 없습니다."
            )
        await db.commit()
    except ContentAccessDenied as exc:
        await db.rollback()
        raise access_denied(exc) from exc
    except InsufficientCredit as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail={
                "code": "INSUFFICIENT_CREDIT",
                "message": "크레딧이 부족합니다.",
                "required": exc.required,
                "available": exc.available,
            },
        ) from exc
    except WebDailyLimitError as exc:
        await db.rollback()
        raise exc.http_error() from exc
    except SpecialClipCommerceError as exc:
        await db.rollback()
        status_code = (
            status.HTTP_404_NOT_FOUND
            if exc.code == "SPECIAL_CLIP_NOT_FOUND"
            else status.HTTP_409_CONFLICT
        )
        raise HTTPException(
            status_code=status_code,
            detail={"code": exc.code, "message": exc.message, **exc.context},
        ) from exc

    entitlement = result.entitlement
    wallet = result.wallet
    return SpecialClipPurchaseResponse(
        # 해외 접속자 무료면 소장 기록이 없다 — id 는 0("기록 없는 무료"), 가격·차감도 0.
        entitlement_id=entitlement.id if entitlement is not None else 0,
        asset_ref=result.asset.ref,
        credit_price=entitlement.credit_price if entitlement is not None else 0,
        spent_paid_credit=entitlement.spent_paid_credit if entitlement is not None else 0,
        spent_free_credit=entitlement.spent_free_credit if entitlement is not None else 0,
        balance=wallet.total_credit,
        paid_credit=wallet.paid_credit,
        free_credit=wallet.free_credit,
        already_purchased=result.already_purchased,
        url=storage.media_url(storage_key),
    )
