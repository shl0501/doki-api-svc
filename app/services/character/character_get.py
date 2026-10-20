from dataclasses import dataclass, field

from sqlalchemy import exists, func, select
from sqlalchemy.orm import aliased
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character import Character
from app.models.character.character_clip import CharacterClip
from app.models.character.character_follow import CharacterFollow
from app.models.character.character_media import ProfileUsage
from app.models.character.character_profile_card import CharacterProfileCard
from app.models.character.character_stage import CharacterStage
from app.models.character.character_stage_intro_page import CharacterStageIntroPage
from app.models.character.character_stage_intro_panel import CharacterStageIntroPanel
from app.models.gallery.gallery import Gallery
from app.models.media.file_store import FileStore
from app.models.member.content_locale import DEFAULT_CONTENT_LOCALE
from app.services import app_settings, storage
from app.services.character.media import list_media_links
from app.services.content_access import app_hidden_media_ids
from app.services.content_localization import stage_label, stage_story


@dataclass
class CharacterProfileResult:
    character: Character
    gallery_count: int
    is_following: bool | None
    profile_photo_url: str | None = None
    profile_video_url: str | None = None
    # 관계 단계 → 그 단계의 미리보기 영상 URL(ADR-0016). 단계가 오르면 의상·장소가 통째로
    # 바뀌므로 "이번 단계의 그 사람"을 보여 주는 자리다. 아직 안 만든 단계는 키가 없다.
    stage_preview_urls: dict[str, str] = field(default_factory=dict)
    #: 실제로 세트가 있어 통화를 걸 수 있는 단계. 앱의 단계 선택은 이 목록만 본다.
    available_stages: list[int] = field(default_factory=list)
    #: 단계 카드에 필요한 것들 — 이름·종류. 세트가 있는 단계만 담는다.
    #: 잠금 여부는 회원 진행을 아는 라우트가 얹는다.
    stage_options: list[dict] = field(default_factory=list)
    # 관계 단계 → 그 단계 미션의 결말 영상(ADR-0015). 통화가 끝나 성패가 갈릴 때 튼다.
    # 아직 안 만든 단계는 키가 없고, 클라이언트는 없으면 결말 영상 없이 넘어간다.
    stage_success_urls: dict[str, str] = field(default_factory=dict)
    stage_fail_urls: dict[str, str] = field(default_factory=dict)
    # 관계 단계 → 그 단계의 대표 사진. 카드를 여러 장 띄우는 화면(옷 고르기 등)이
    # 영상 대신 쓴다. 아직 안 만든 단계는 키가 없다.
    stage_photo_urls: dict[str, str] = field(default_factory=dict)
    #: 프로필 카드에 실을 신상. 요청한 언어의 값이 없으면 한국어 값이다.
    card: dict = field(default_factory=dict)


#: `character` 에 한국어 정본이 있는 신상 항목. 다른 언어는 프로필 카드 줄의 번역으로 덮는다.
_BASE_CARD_FIELDS = ("name", "tagline", "description", "job", "hobby", "likes", "tmi")
#: 프로필 카드 표에만 있는 항목.
_EXTRA_CARD_FIELDS = (
    "mbti", "favorite_foods", "favorite_drink", "dislikes", "ideal_date", "everyday_habit", "tmi_items",
    "tags",
)


# 만남 전 이야기의 사진. 행은 미디어를 가리키고 주소는 그 원본 파일의 키로 만든다(ADR-0032) —
# 행의 `image_url` 은 원천 이름일 뿐 내려주지 않는다. 연결이 아직 없는 사진은 주소가 없다.
story_image = aliased(FileStore)


def _story_image_on(media_id_column):
    return (story_image.media_id == media_id_column) & (story_image.variant_type == "original")


def _story_image_url(key: str | None) -> str | None:
    return storage.media_url(key) if key else None


async def _profile_card(db: AsyncSession, character: Character, locale: str) -> dict:
    """신상 항목을 칸마다 고른다 — 요청한 언어 → 한국어 카드 → `character` 컬럼."""
    rows = (
        await db.scalars(
            select(CharacterProfileCard).where(
                CharacterProfileCard.character_id == character.id,
                CharacterProfileCard.locale.in_({locale, DEFAULT_CONTENT_LOCALE}),
            )
        )
    ).all()
    by_locale = {row.locale: row for row in rows}
    ordered = [by_locale[code] for code in (locale, DEFAULT_CONTENT_LOCALE) if code in by_locale]
    card: dict = {}
    for name in _BASE_CARD_FIELDS + _EXTRA_CARD_FIELDS:
        value = next((getattr(row, name) for row in ordered if getattr(row, name)), None)
        if value is None and name in _BASE_CARD_FIELDS:
            value = getattr(character, name)
        card[name] = value
    return card


async def get_character_profile(
    db: AsyncSession,
    character_id: int,
    member_id: int | None = None,
    locale: str = DEFAULT_CONTENT_LOCALE,
) -> CharacterProfileResult | None:
    character = await db.get(Character, character_id)
    if not character:
        return None

    gallery_count = await db.scalar(
        select(func.count(Gallery.id)).where(Gallery.character_id == character_id)
    )

    # 실제로 세트가 있는 단계. 클립이 한 편뿐인 단계(서지안 2단계처럼 자산이
    # 덜 올라온 자리)를 목록에 넣으면 빈 통화로 들어가므로 최소 편수로 거른다.
    # 대기·말하기만 있고 감정 클립이 없으면 통화가 성립하지 않는다(`stage.min_clips`).
    min_clips = await app_settings.get(db, app_settings.STAGE_MIN_CLIPS)
    available_stages = list(
        (
            await db.execute(
                select(CharacterStage.stage_no).select_from(CharacterClip).join(CharacterStage, CharacterStage.id == CharacterClip.character_stage_id)
                .where(
                    CharacterStage.character_id == character_id,
                    CharacterClip.status == "live",
                )
                .group_by(CharacterStage.stage_no)
                .having(func.count(CharacterClip.id) >= min_clips)
                .order_by(CharacterStage.stage_no)
            )
        ).scalars()
    )

    is_following = None
    if member_id is not None:
        is_following = await db.scalar(
            select(
                exists().where(
                    CharacterFollow.character_id == character_id,
                    CharacterFollow.member_id == member_id,
                )
            )
        )

    # 프로필 슬롯(ADR-0010) 미디어. 같은 usage_type이 여러 개면 content_order 첫 행을 쓴다
    # — 탐색 피드(list_explore)와 같은 규칙이라 두 화면이 같은 파일을 가리킨다.
    profile_photo_url = None
    profile_video_url = None
    stage_preview_urls: dict[str, str] = {}
    stage_success_urls: dict[str, str] = {}
    stage_fail_urls: dict[str, str] = {}
    stage_photo_urls: dict[str, str] = {}
    stage_slots = {
        ProfileUsage.STAGE_PREVIEW: stage_preview_urls,
        ProfileUsage.STAGE_SUCCESS: stage_success_urls,
        ProfileUsage.STAGE_FAIL: stage_fail_urls,
        ProfileUsage.STAGE_PHOTO: stage_photo_urls,
    }
    slot_links = await list_media_links(
        db,
        character_id,
        [ProfileUsage.PROFILE_PHOTO, ProfileUsage.EXPLORE_VIDEO, *stage_slots],
    )
    # 앱에서 숨긴 파일은 슬롯에서 뺀다(키가 없으면 앱은 그 단계 사진·영상 없이 그린다).
    # 웹 요청이면 빈 집합이다.
    hidden_slots = await app_hidden_media_ids(db, [cm.media_id for cm, _ in slot_links])
    for cm, key in slot_links:
        if cm.media_id in hidden_slots:
            continue
        if cm.usage_type == ProfileUsage.PROFILE_PHOTO:
            if profile_photo_url is None:
                profile_photo_url = storage.media_url(key)
        elif cm.usage_type == ProfileUsage.EXPLORE_VIDEO:
            if profile_video_url is None:
                profile_video_url = storage.media_url(key)
        elif cm.usage_type in stage_slots and cm.character_stage is not None:
            # 한 단계에 한 편이다. 같은 단계가 여러 행이면 content_order 가 앞선 것을 쓴다
            # — 프로필 사진·영상과 같은 규칙이라 화면들이 같은 파일을 가리킨다.
            stage_slots[cm.usage_type].setdefault(str(cm.character_stage.stage_no), storage.media_url(key))

    # 단계 이름·종류. 앱이 "여자친구"·"특전" 같은 이름을 코드에 박지 않게 서버가 준다 —
    # 특전(4단계)은 앱의 이름 배열이 3개뿐이라 이름이 없어 표시가 안 됐다.
    stage_rows = (
        await db.execute(
            select(
                CharacterStage.stage_no,
                CharacterStage.mode,
                CharacterStage.display_name,
                CharacterStage.intro_story,
            )
            .where(CharacterStage.character_id == character_id)
            .order_by(CharacterStage.stage_no)
        )
    ).all()
    labels = {int(no): (kind, label, story) for no, kind, label, story in stage_rows}

    # 진입 소개. 장 단위로 쪼개져 있어 단계마다 모아 준다.
    #
    # 사진이 비어 있으면 채우지 않고 그대로 둔다 — 앱이 그 단계 사진으로 떨어지는데,
    # 여기서 미리 채우면 나중에 장별 사진이 들어와도 어느 쪽이 정본인지 알 수 없다.
    intro_rows = (
        await db.execute(
            select(
                CharacterStage.stage_no,
                CharacterStageIntroPage.page_no,
                CharacterStageIntroPage.title,
                CharacterStageIntroPage.body,
                story_image.key,
                story_image.media_id,
            )
            .join(CharacterStage, CharacterStage.id == CharacterStageIntroPage.character_stage_id)
            .outerjoin(story_image, _story_image_on(CharacterStageIntroPage.image_media_id))
            .where(CharacterStage.character_id == character_id)
            .order_by(CharacterStage.stage_no, CharacterStageIntroPage.page_no)
        )
    ).all()
    intro_pages: dict[int, list[dict]] = {}
    hidden_pages = await app_hidden_media_ids(db, [row[5] for row in intro_rows])
    for stage_no, page_no, title, body, image_key, image_media_id in intro_rows:
        # 앱에서 숨긴 사진은 비운다 — 장은 남고 앱이 단계 사진으로 떨어진다.
        if image_media_id in hidden_pages:
            image_key = None
        intro_pages.setdefault(int(stage_no), []).append(
            {"page": int(page_no), "title": title, "body": body, "image": _story_image_url(image_key)}
        )

    # 웹툰 인트로(독백+사진 패널). 채워진 단계는 새 앱이 intro(넘김 장) 대신 이걸 그린다.
    panel_rows = (
        await db.execute(
            select(
                CharacterStage.stage_no,
                CharacterStageIntroPanel.locale,
                CharacterStageIntroPanel.panel_no,
                CharacterStageIntroPanel.panel_type,
                CharacterStageIntroPanel.text,
                story_image.key,
                CharacterStageIntroPanel.choices,
                CharacterStageIntroPanel.label,
                CharacterStageIntroPanel.action_text,
                CharacterStageIntroPanel.presentation,
                story_image.media_id,
                CharacterStageIntroPanel.profile,
            )
            .join(CharacterStage, CharacterStage.id == CharacterStageIntroPanel.character_stage_id)
            .outerjoin(story_image, _story_image_on(CharacterStageIntroPanel.image_media_id))
            .where(
                CharacterStage.character_id == character_id,
                CharacterStageIntroPanel.locale.in_({locale, DEFAULT_CONTENT_LOCALE}),
            )
            .order_by(CharacterStage.stage_no, CharacterStageIntroPanel.panel_no)
        )
    ).all()
    # 단계마다 한 벌만 준다. 요청한 언어의 벌이 있으면 그것을, 없으면 한국어 벌을 쓴다 —
    # 두 언어의 패널을 섞지 않는다(번호가 같아도 내용의 흐름이 다를 수 있다).
    panels_by_locale: dict[int, dict[str, list[dict]]] = {}
    hidden_panels = await app_hidden_media_ids(db, [row[10] for row in panel_rows])
    for stage_no, panel_locale, panel_no, panel_type, panel_text, image_key, choices, label, action_text, presentation, image_media_id, profile in panel_rows:
        # 앱에서 숨긴 사진 칸은 칸째 뺀다. 사진만 비우면 앱이 빈 회색 칸(placeholder)을 그린다.
        if image_media_id in hidden_panels:
            continue
        panels_by_locale.setdefault(int(stage_no), {}).setdefault(panel_locale, []).append(
            {"no": int(panel_no), "type": panel_type, "text": panel_text, "image": _story_image_url(image_key),
             "choices": choices, "label": label, "action_text": action_text, "presentation": presentation,
             "profile": profile}
        )
    intro_panels: dict[int, list[dict]] = {
        stage_no: sets.get(locale) or ([] if locale != DEFAULT_CONTENT_LOCALE else sets.get(DEFAULT_CONTENT_LOCALE) or [])
        for stage_no, sets in panels_by_locale.items()
    }

    stage_options = [
        {
            "index": n,
            "label": stage_label(labels.get(n, ("MISSION", None, None))[1], n, locale),
            "mode": labels.get(n, ("MISSION", "", None))[0],
            "story": stage_story(character.handle, n, locale, labels.get(n, ("MISSION", "", None))[2]),
            "intro": intro_pages.get(n, []) if locale == DEFAULT_CONTENT_LOCALE else [],
            "intro_panels": intro_panels.get(n, []),
        }
        for n in available_stages
    ]

    return CharacterProfileResult(
        character=character,
        gallery_count=gallery_count or 0,
        is_following=is_following,
        available_stages=available_stages,
        stage_options=stage_options,
        profile_photo_url=profile_photo_url,
        profile_video_url=profile_video_url,
        stage_preview_urls=stage_preview_urls,
        stage_success_urls=stage_success_urls,
        stage_fail_urls=stage_fail_urls,
        stage_photo_urls=stage_photo_urls,
        card=await _profile_card(db, character, locale),
    )
