"""Validate and copy a UID-addressed chat-svc catalog into ledger slots."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character import Character
from app.models.character.character_chapter import CharacterChapter

logger = logging.getLogger("dokilabs.admin")
EXPECTED_ENTRY_STAGE = {1: "STRANGER", 2: "ACQUAINTANCE", 3: "FLIRTING"}


class ChapterSyncError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ParsedChapter:
    number: int
    chapter_uid: UUID
    chapter_slug: str | None
    title: str
    goal: str
    turn_limit: int
    chat_chapter_revision: str | None


@dataclass(frozen=True)
class ParsedCatalog:
    character_uid: UUID
    main_chapters: list[ParsedChapter]
    free_chat_chapters: list["ParsedFreeChatChapter"]

    @property
    def chapters(self) -> list[ParsedChapter]:
        """기존 호출부가 동기화할 platform 진행 슬롯 세 개를 반환한다."""
        return self.main_chapters


@dataclass(frozen=True)
class ParsedFreeChatChapter:
    number: int
    chapter_uid: UUID


@dataclass(frozen=True)
class SyncResult:
    synced: int
    synced_at: datetime
    chapters: list[CharacterChapter]


def _invalid(message: str) -> ChapterSyncError:
    return ChapterSyncError("stage_mismatch", message)


def _uid(raw: object, label: str) -> UUID:
    if not isinstance(raw, str):
        raise ChapterSyncError("uid_mismatch", f"{label}가 UUID가 아닙니다: {raw!r}")
    try:
        value = UUID(raw)
    except ValueError as error:
        raise ChapterSyncError(
            "uid_mismatch", f"{label}가 UUID가 아닙니다: {raw!r}"
        ) from error
    if str(value) != raw:
        raise ChapterSyncError(
            "uid_mismatch", f"{label}가 정규 UUID 문자열이 아닙니다: {raw!r}"
        )
    return value


def _one(raw: object) -> ParsedChapter:
    if not isinstance(raw, dict):
        raise _invalid("챕터 항목이 객체가 아닙니다.")
    number = raw.get("number")
    if (
        not isinstance(number, int)
        or isinstance(number, bool)
        or number not in EXPECTED_ENTRY_STAGE
    ):
        raise ChapterSyncError(
            "uid_mismatch", f"챕터 number는 1~3 정수여야 합니다: {number!r}"
        )
    expected_stage = EXPECTED_ENTRY_STAGE[number]
    mode = raw.get("mode", "CHAPTER")
    if mode != "CHAPTER":
        raise _invalid(f"{number}번 메인 챕터의 mode가 CHAPTER가 아닙니다: {mode!r}")
    entry_stage = raw.get("entryStage")
    if entry_stage != expected_stage:
        raise _invalid(
            f"{number}번 챕터의 entryStage가 {expected_stage}가 아닙니다: "
            f"{entry_stage!r}"
        )
    chapter_slug = raw.get("chapterSlug")
    if chapter_slug is not None and not isinstance(chapter_slug, str):
        raise _invalid(f"{number}번 챕터의 chapterSlug가 문자열이 아닙니다.")
    title = raw.get("title")
    goal = raw.get("goal")
    for name, value in (("title", title), ("goal", goal)):
        if not isinstance(value, str) or not value.strip():
            raise _invalid(f"{number}번 챕터의 {name}가 비어 있습니다.")
    if len(title) > 200:
        raise _invalid(f"{number}번 챕터의 title이 200자를 초과합니다.")
    turn_limit = raw.get("turnLimit")
    if (
        not isinstance(turn_limit, int)
        or isinstance(turn_limit, bool)
        or not 1 <= turn_limit <= 32767
    ):
        raise _invalid(
            f"{number}번 챕터의 turnLimit이 1~32767 정수가 아닙니다: "
            f"{turn_limit!r}"
        )
    revision = raw.get("chapterRevision")
    if revision is not None and not isinstance(revision, str):
        raise _invalid(f"{number}번 챕터의 chapterRevision이 문자열이 아닙니다.")
    if revision is not None and len(revision) > 200:
        raise _invalid(
            f"{number}번 챕터의 chapterRevision이 200자를 초과합니다."
        )
    return ParsedChapter(
        number=number,
        chapter_uid=_uid(raw.get("chapterUid"), f"{number}번 챕터 chapterUid"),
        chapter_slug=chapter_slug,
        title=title,
        goal=goal,
        turn_limit=turn_limit,
        chat_chapter_revision=revision,
    )


def _one_free_chat(raw: object, *, expected_number: int) -> ParsedFreeChatChapter:
    if not isinstance(raw, dict):
        raise _invalid("FREE_CHAT 챕터 항목이 객체가 아닙니다.")
    number = raw.get("number")
    if not isinstance(number, int) or isinstance(number, bool) or number != expected_number:
        raise ChapterSyncError(
            "uid_mismatch",
            f"FREE_CHAT 챕터 number가 순서와 일치하지 않습니다: {number!r}",
        )
    if raw.get("mode") != "FREE_CHAT":
        raise _invalid(f"{number}번 FREE_CHAT 챕터의 mode가 FREE_CHAT이 아닙니다.")
    if raw.get("entryStage") != "DATING":
        raise _invalid(f"{number}번 FREE_CHAT 챕터의 entryStage가 DATING이 아닙니다.")
    if raw.get("turnLimit") is not None:
        raise _invalid(f"{number}번 FREE_CHAT 챕터의 turnLimit이 null이 아닙니다.")
    return ParsedFreeChatChapter(
        number=number,
        chapter_uid=_uid(raw.get("chapterUid"), f"{number}번 챕터 chapterUid"),
    )


def parse_chapters(payload: dict) -> ParsedCatalog:
    raw_payload = payload if isinstance(payload, dict) else {}
    character_uid = _uid(raw_payload.get("characterUid"), "characterUid")
    raw_chapters = raw_payload.get("chapters")
    if not isinstance(raw_chapters, list):
        raise ChapterSyncError("uid_mismatch", "chat-svc 챕터 목록이 없습니다.")
    if len(raw_chapters) < 3:
        raise ChapterSyncError(
            "uid_mismatch",
            f"원장 슬롯과 대조할 메인 챕터가 3개보다 적습니다: {len(raw_chapters)}개",
        )
    main_chapters = [_one(raw) for raw in raw_chapters[:3]]
    free_chat_chapters = [
        _one_free_chat(raw, expected_number=number)
        for number, raw in enumerate(raw_chapters[3:], start=4)
    ]
    numbers = [chapter.number for chapter in main_chapters]
    if sorted(numbers) != [1, 2, 3]:
        raise ChapterSyncError(
            "uid_mismatch", f"챕터 number가 원장 슬롯과 일치하지 않습니다: {numbers}"
        )
    chapter_uids = [
        chapter.chapter_uid for chapter in (*main_chapters, *free_chat_chapters)
    ]
    if len(set(chapter_uids)) != len(chapter_uids):
        raise ChapterSyncError(
            "uid_mismatch", f"챕터 UID가 중복됩니다: {chapter_uids}"
        )
    return ParsedCatalog(
        character_uid=character_uid,
        main_chapters=main_chapters,
        free_chat_chapters=free_chat_chapters,
    )


async def list_chapters(
    db: AsyncSession, character_id: int
) -> list[CharacterChapter]:
    rows = await db.scalars(
        select(CharacterChapter)
        .where(CharacterChapter.character_id == character_id)
        .order_by(CharacterChapter.number)
    )
    return list(rows)


async def apply_chapters(
    db: AsyncSession,
    character_id: int,
    character_uid: str | UUID,
    parsed: ParsedCatalog,
) -> SyncResult:
    ledger_character_uid = (
        character_uid if isinstance(character_uid, UUID) else UUID(character_uid)
    )
    if parsed.character_uid != ledger_character_uid:
        raise ChapterSyncError(
            "uid_mismatch",
            "카탈로그 characterUid가 원장 characterUid와 일치하지 않습니다.",
        )
    slots = await list_chapters(db, character_id)
    if len(slots) != 3 or [slot.number for slot in slots] != [1, 2, 3]:
        raise ChapterSyncError(
            "uid_mismatch",
            f"원장의 챕터 슬롯이 정확한 1~3번 세 개가 아닙니다: {len(slots)}개",
        )
    by_uid = {slot.chapter_uid: slot for slot in slots}
    if len(by_uid) != 3:
        raise ChapterSyncError("uid_mismatch", "원장의 챕터 UID가 중복됩니다.")
    for chapter in parsed.chapters:
        slot = by_uid.get(chapter.chapter_uid)
        if slot is None:
            raise ChapterSyncError(
                "uid_mismatch",
                f"{chapter.number}번 챕터 UID가 원장 슬롯에 없습니다.",
            )
        if slot.number != chapter.number:
            raise ChapterSyncError(
                "uid_mismatch",
                f"{chapter.chapter_uid}의 number가 원장 슬롯과 일치하지 않습니다.",
            )

    synced_at = datetime.now(timezone.utc)
    for chapter in parsed.chapters:
        row = by_uid[chapter.chapter_uid]
        row.chapter_slug = chapter.chapter_slug
        row.title = chapter.title
        row.goal = chapter.goal
        row.turn_limit = chapter.turn_limit
        row.chat_chapter_revision = chapter.chat_chapter_revision
        row.synced_at = synced_at
    await db.flush()
    logger.info("character chapters synced | character_id=%s synced=3", character_id)
    return SyncResult(synced=3, synced_at=synced_at, chapters=slots)


async def sync_character_chapters(
    db: AsyncSession, character: Character, catalog: dict
) -> list[CharacterChapter]:
    """Validate every UID before mutating, then flush all three slots together."""
    parsed = parse_chapters(catalog)
    result = await apply_chapters(
        db, character.id, character.character_uid, parsed
    )
    return result.chapters
