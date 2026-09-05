"""chat-svc 위임 — 관계 진행의 정본을 chat-svc 에 둔다.

chat-svc 는 챕터 3장(친해지기 → 썸타기 → 고백하기)을 돌리고 그 끝에서 **결정론으로**
정산한다. 우리 `member_character.stage` 와 같은 축이고, 판정은 저쪽이 훨씬 정교하다
(증거 누적 · 4축 평가 · `ChapterJudge`). 그래서 정본을 저쪽에 넘기고 이쪽은 미러로 둔다.

> ⚠️ **이 방향은 뒤집히기로 결정됐다 — ADR-0017.** 관계 진행의 정본은 api-svc 가 갖고,
> chat-svc 는 run 결과의 판정과 응답 생성만 한다. 이 모듈이 chat-svc 의 journey 를 정본으로
> 삼는 지금 모양은 그 이행 순서 4단계에서 바뀐다. 그때까지는 현행이 유효하다.
> (ADR-0015 는 ADR-0017 로 대체됐다 — 소유권 원칙만 살아남고 메커니즘은 폐기됐다.)

3 CHAPTER와 하나 이상의 FREE_CHAT catalog 동기화가 끝난 캐릭터만 호출부에서
이 모듈로 위임한다.
서비스 경계에는 원장의 character UID와 journey가 반환한 chapter UID만 전달한다.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
import uuid

from app.config import get_settings
from app.services.character import relationship
from app.services.character.chat_svc_http import ChatSvcRest

logger = logging.getLogger(__name__)


# ─────────────────────────── 전송 계층 ───────────────────────────
#
# HTTP 조립(URL·헤더·타임아웃·예외)은 전부 `ChatSvcRest` 가 한다. 운영에서는
# lifespan 이 공유 클라이언트를 꽂아 주고, 안 꽂혀 있으면(테스트, lifespan 밖)
# 요청마다 일회용 클라이언트로 돈다 — 예전의 매 호출 생성과 같은 수준이라
# 어느 컨텍스트에서도 죽지 않는다.

_transport: ChatSvcRest | None = None


def set_transport(transport: ChatSvcRest | None) -> None:
    """lifespan 이 기동 때 공유 전송을 꽂고, 종료 때 None 으로 뽑는다."""
    global _transport
    _transport = transport


def _rest() -> ChatSvcRest:
    return _transport if _transport is not None else ChatSvcRest(None, get_settings())


async def _is_usable(member_id: int, run_id: str) -> bool:
    """이 run 이 아직 대사를 받을 수 있는가. 모르면 그렇다고 본다."""
    res = await _rest().get(ChatSvcRest.run_path(run_id), member_id=member_id)
    if res is None:
        return True
    if res.status_code != 200:
        return False
    body = res.json()
    # 상태는 최상위가 아니라 chapter 안에 있다. 남은 턴이 0 이면 다음 발화에서
    # 곧바로 RESOLVING 으로 넘어가므로 지금 정산해 두는 편이 낫다.
    active = (body.get("chapter") or {}).get("status") == "ACTIVE"
    remaining = (body.get("turn") or {}).get("remaining")
    return active and (remaining is None or remaining > 0)


@dataclass(frozen=True)
class Settlement:
    """정산 결과. 통화의 성패가 여기서 정해진다."""

    #: PASS 면 그 챕터를 깬 것이다.
    passed: bool
    #: 4축 최종값. 누적 호감도에 더할 재료다.
    axes: dict | None = None
    #: 왜 그렇게 판정됐는지. 실패 사유를 화면에 쓰려면 이걸 본다.
    reason_codes: tuple[str, ...] = ()
    #: 정산 뒤 열린 다음 챕터. 없으면 그대로다.
    next_chapter_uid: uuid.UUID | None = None
    #: 캐릭터의 마지막 대사. **정산 전용 finalize 이후로는 항상 None 이다.**
    #: chat-svc 가 종단 대사를 더 이상 생성하지 않는다(`characterDialogue` 부재).
    #: 필드를 남겨 두는 이유는 앱 응답 계약(`final_dialogue`)이 이미 nullable 이라
    #: 지우면 계약만 흔들고 얻는 게 없기 때문이다.
    dialogue: str | None = None


async def finalize_run(member_id: int, run_id: str) -> Settlement | None:
    """판을 닫고 성패를 받아 온다. 실패하면 None — 호출부가 판단을 대신해야 한다."""
    body = await _finalize_raw(member_id, run_id)
    if body is None:
        return None
    next_chapter_uid = None
    if body.get("unlockedChapterUid") is not None:
        raw_uid = body["unlockedChapterUid"]
        try:
            next_chapter_uid = (
                uuid.UUID(raw_uid) if isinstance(raw_uid, str) else None
            )
        except ValueError:
            next_chapter_uid = None
        if next_chapter_uid is None or str(next_chapter_uid) != raw_uid:
            logger.warning(
                "chat_svc.finalize_invalid_unlocked_chapter_uid run=%s", run_id
            )
            return None
    settlement = body.get("settlement") or {}
    return Settlement(
        passed=(settlement.get("outcome") == "PASS"),
        axes=(body.get("relationship") or {}).get("axes") or None,
        reason_codes=tuple(settlement.get("reasonCodes") or ()),
        next_chapter_uid=next_chapter_uid,
        # 정산 전용 finalize 는 이 키를 안 보낸다. 옛 응답과 섞여도 되도록 읽기는 한다.
        dialogue=body.get("characterDialogue"),
    )


async def _finalize_raw(member_id: int, run_id: str) -> dict | None:
    """턴을 다 쓴 run 을 정산한다.

    chat-svc 는 여기서 4축을 평가해 챕터를 PASSED/FAILED 로 확정한다. 이걸 안 부르면
    챕터가 RESOLVING 에 머물러 **다음 run 을 열 수도, 단계가 오를 수도 없다.**
    미션 성공이 단계로 이어지는 지점이 바로 여기다.
    """
    try:
        res = await _rest().post(
            ChatSvcRest.run_path(run_id, "finalize"),
            member_id=member_id,
            json={"clientActionId": uuid.uuid4().hex},
            # 정산은 4축 평가라 수십 초가 걸린다 — 조회용 3초로는 반드시 끊긴다.
            timeout=get_settings().chat_svc_turn_timeout_seconds,
        )
        if res is None:
            return None
        if res.status_code == 200:
            body = res.json()
            logger.info(
                "chat_svc.finalized run=%s chapter=%s stage=%s",
                run_id,
                (body.get("chapter") or {}).get("status"),
                (body.get("relationship") or {}).get("stage"),
            )
            return body
        logger.warning("chat_svc.finalize status=%s run=%s", res.status_code, run_id)
    except Exception:  # noqa: BLE001
        logger.warning("chat_svc.finalize_failed run=%s", run_id, exc_info=True)
    return None


async def close_run_on_exit(member_id: int, run_id: str) -> bool:
    """사용자 나가기를 run 종류에 맞는 무정산 종료 명령으로 보낸다.

    챕터 도전은 `/abandon`으로 `ABANDONED` 처리해 재도전을 열고, 관계 완주 뒤
    FREE_CHAT은 `/end`로 `COMPLETED` 처리한다. 판별 기준은 로컬 stage나 문자열
    mode가 아니라 chat-svc 계약의 `chapter.turnLimit` 부재 여부다.

    실패해도 로컬 통화 종료 자체는 막지 않는다. 사용자는 이미 나가는 중이며,
    호출부는 기존 정책대로 실패를 로그로만 남긴다.
    """
    rest = _rest()
    if not rest.configured:
        return False
    try:
        current = await rest.get(ChatSvcRest.run_path(run_id), member_id=member_id)
        if current is None or current.status_code != 200:
            logger.warning(
                "chat_svc.exit_read status=%s run=%s",
                None if current is None else current.status_code,
                run_id,
            )
            return False
        chapter = current.json().get("chapter")
        if not isinstance(chapter, dict) or "turnLimit" not in chapter:
            logger.warning("chat_svc.exit_invalid_contract run=%s", run_id)
            return False
        turn_limit = chapter["turnLimit"]
        if turn_limit is None:
            action = "end"
            payload = {"clientActionId": uuid.uuid4().hex}
        elif isinstance(turn_limit, int) and not isinstance(turn_limit, bool) and turn_limit > 0:
            action = "abandon"
            payload = {}
        else:
            logger.warning("chat_svc.exit_invalid_turn_limit run=%s", run_id)
            return False
        res = await rest.post(
            ChatSvcRest.run_path(run_id, action),
            member_id=member_id,
            json=payload,
        )
        if res is not None and res.status_code == 200:
            logger.info("chat_svc.exit_closed action=%s run=%s", action, run_id)
            return True
        logger.warning(
            "chat_svc.exit_close status=%s action=%s run=%s",
            None if res is None else res.status_code,
            action,
            run_id,
        )
    except Exception:  # noqa: BLE001
        logger.warning("chat_svc.exit_close_failed run=%s", run_id, exc_info=True)
    return False


async def active_run(member_id: int, character_uid: uuid.UUID) -> str | None:
    """이 사람의 진행 중인 판. 없으면 None."""
    rest = _rest()
    if not rest.configured:
        return None
    try:
        res = await rest.get(rest.journey_path(str(character_uid)), member_id=member_id)
        if res is None or res.status_code != 200:
            return None
        return next(
            (c["activeRunId"] for c in (res.json().get("chapters") or []) if c.get("activeRunId")),
            None,
        )
    except Exception:  # noqa: BLE001 — 못 찾으면 판정을 못 할 뿐이다
        logger.warning(
            "chat_svc.active_run_failed character_uid=%s", character_uid, exc_info=True
        )
        return None



# ─────────────────────── 통화 한 판 = 챕터 한 판 ───────────────────────
#
# 통화에 새로 들어오면 지난 판의 대화가 이어지면 안 된다. 남은 턴도 지난 판이
# 깎아 먹은 채로 시작한다(15턴 중 8턴 남은 상태로 시작하는 식).
#
# chat-svc 는 run 을 버리는 API 가 없다 — 활성 run 이 있으면 새 세션을 열어도 같은
# run 을 돌려준다. 접는 유일한 방법이 정산이다. 그래서 여기서 정산해 접는다.
# 정산은 수십 초가 걸리므로 통화 시작을 막지 않고 배경에서 돌리고, 첫 턴이
# 그 사이에 오면 `ensure_run` 이 끝날 때까지 기다린다.

#: (member_id, character_uid) -> 진행 중인 정산 작업.
_resets: dict[tuple[int, uuid.UUID], asyncio.Task] = {}


def _reap(registry: dict[tuple[int, uuid.UUID], asyncio.Task], key: tuple[int, uuid.UUID], label: str):
    """배경 태스크가 끝나면 레지스트리에서 지우고, 죽었으면 그 이유를 남긴다.

    **실패를 삼키지 않는다.** 배경 태스크는 예외가 나도 아무도 안 본다. 실제로
    삭제된 함수를 부르고 있었는데(NameError) 조용히 죽어, 통화를 새로 시작해도
    지난 판이 안 접히고 대화가 이어졌다.

    정리도 같은 자리에서 한다 — 끝난 태스크를 안 지우면 (member, character) 키가
    프로세스 수명 동안 무한히 쌓인다. 같은 키에 새 태스크가 이미 들어섰을 수
    있으므로 **내 태스크일 때만** 지운다.
    """

    def _done(task: asyncio.Task) -> None:
        if registry.get(key) is task:
            registry.pop(key, None)
        if task.cancelled():
            return
        if (error := task.exception()) is not None:
            logger.error("chat_svc.%s_failed", label, exc_info=error)

    return _done


def reset_for_new_call(
    member_id: int, ledger_character_id: int, character_uid: uuid.UUID
) -> None:
    """새 통화가 시작됐다. 진행 중인 챕터 run 을 접는다. 실패해도 통화는 진행된다."""
    key = (member_id, character_uid)
    running = _resets.get(key)
    if running is not None and not running.done():
        return
    task = asyncio.create_task(
        _close_active_run(member_id, ledger_character_id, character_uid)
    )
    task.add_done_callback(_reap(_resets, key, "reset"))
    _resets[key] = task


async def _close_active_run(
    member_id: int, ledger_character_id: int, character_uid: uuid.UUID
) -> None:
    rest = _rest()
    if not rest.configured:
        return
    try:
        res = await rest.get(rest.journey_path(str(character_uid)), member_id=member_id)
        if res is None or res.status_code != 200:
            return
        run_id = next(
            (
                c["activeRunId"]
                for c in (res.json().get("chapters") or [])
                if c.get("activeRunId")
            ),
            None,
        )
        if run_id is None:
            return
        got = await rest.get(ChatSvcRest.run_path(run_id), member_id=member_id)
        used = (
            ((got.json().get("turn") or {}).get("used") or 0)
            if got is not None and got.status_code == 200
            else 1
        )
    except Exception:  # noqa: BLE001
        logger.warning(
            "chat_svc.reset_lookup_failed character_uid=%s", character_uid, exc_info=True
        )
        return

    # 한 마디도 안 한 run 은 이미 새 판이다. 접으면 멀쩡한 판을 실패로 만든다.
    if used == 0:
        return
    logger.info("chat_svc.reset run=%s used=%s → 정산", run_id, used)
    await _accumulate(
        member_id, ledger_character_id, run_id, await _finalize_raw(member_id, run_id)
    )


async def ensure_run(
    member_id: int, ledger_character_id: int, character_uid: uuid.UUID
) -> str | None:
    """이 사람의 진행 중인 run. 없으면 journey 상태로 고른 챕터로 연다.

    journey 의 `activeRunId` 를 먼저 본다 — 열린 run 이 있는데 새로 만들면 409 다.
    """
    await _settle_pending(member_id, character_uid)
    await await_finalize(member_id, ledger_character_id)
    return await _open_run(
        member_id, ledger_character_id, character_uid, prefix="chat_svc"
    )


@dataclass(frozen=True)
class _NextChapter:
    """열 챕터와, 그 챕터가 이어받을 조상 run."""

    chapter_uid: str
    #: 직전 챕터를 깬 run. 게이트 챕터에만 실린다 — 통화는 계보를 스스로 만든다.
    carryover_from_run_id: str | None


async def _next_chapter(member_id: int, ledger_character_id: int) -> _NextChapter | None:
    """지금 열어야 할 챕터와 그 조상. 우리 단계와 우리 원장으로 푼다(ADR-0017).

    예전에는 chat-svc journey 의 `chapters[].status` 에서 골랐다(`pick_chapter`). 관계
    진행의 정본이 이쪽으로 오면서 저쪽 카드 상태를 보지 않는다 — 게이트 챕터는 선형이고
    단계는 깬 개수라, 단계 `n` 인 사용자가 도전할 것은 `n + 1` 번째 게이트 챕터다.

    조상(`carryoverFromRunId`)도 여기서 정한다. chat-svc 가 playthrough 를 은퇴하면 저쪽은
    "어느 run 에서 이어받나"를 스스로 계산할 수 없다.

    **통화에는 싣지 않는다.** 저쪽 `_create_free_chat` 이 그 필드를 명시적으로 거절한다
    ("free chat computes its own lineage") — 통화의 계보는 선행 챕터 PASS 뒤에 지난 통화들이
    붙는 사슬이라 호출자가 고르지 못한다. 판별자는 `mode` 가 아니라 턴 예산의 부재다.
    """
    from app.db.session import AsyncSessionLocal

    try:
        async with AsyncSessionLocal() as db:
            return await resolve_next_chapter(db, member_id, ledger_character_id)
    except Exception:  # noqa: BLE001 — 카탈로그 조회 실패는 "열 챕터 없음"으로 떨어뜨린다
        logger.warning(
            "chat_svc.chapter_lookup_failed member=%s character=%s",
            member_id, ledger_character_id, exc_info=True,
        )
        return None


async def resolve_next_chapter(
    db, member_id: int, ledger_character_id: int
) -> _NextChapter | None:
    """`_next_chapter` 의 알맹이. 세션을 열지 않으므로 요청 트랜잭션에서도 부를 수 있다."""
    from app.services.character import chapter_catalog

    stage = await relationship.get_stage(
        db, member_id=member_id, character_id=ledger_character_id
    )
    chapter = await chapter_catalog.chapter_for_stage(db, ledger_character_id, stage)
    if chapter is None:
        return None
    carryover = None
    if chapter.turn_limit is not None and stage > 0:
        previous = await chapter_catalog.chapter_for_stage(
            db, ledger_character_id, stage - 1
        )
        if previous is not None:
            carryover = await relationship.last_passed_run_id(
                db,
                member_id=member_id,
                character_id=ledger_character_id,
                chapter_uid=previous.chapter_uid,
            )
    return _NextChapter(str(chapter.chapter_uid), carryover)


async def ensure_run_for_stream(
    member_id: int, ledger_character_id: int, character_uid: uuid.UUID
) -> str | None:
    """대화 SSE 가 쓸 run. 접히는 중이거나 정산 중인 판이 있으면 기다린 뒤 연다."""
    await _settle_pending(member_id, character_uid)
    await await_finalize(member_id, ledger_character_id)
    return await _open_run(
        member_id, ledger_character_id, character_uid, prefix="chat_stream"
    )


async def _settle_pending(member_id: int, character_uid: uuid.UUID) -> None:
    """이 사람·이 캐릭터 UID에 걸린 통화 reset이 끝나기를 기다린다.

    일반 대화와 SSE가 모두 이 대기를 지킨다. 턴 소진 정산은 로컬 ledger ID로
    별도 대기하며, reset registry에는 서비스 경계의 canonical UID만 사용한다.
    """
    # 새 통화가 지난 판을 접는 중이면 끝날 때까지. 안 기다리면 접히는 도중의 run 을
    # 집어서 첫 마디가 지난 판에 들어간다.
    pending = _resets.get((member_id, character_uid))
    if pending is not None and not pending.done():
        try:
            await pending
        except Exception:  # noqa: BLE001
            pass


async def _voice_set_for(character_id: int) -> str | None:
    """캐릭터에 매핑된 voice-service의 영구 UUID voice_id를 읽는다.

    레거시 컬럼명은 `voice.voice_set`이지만 값은 voice 이름이 아니라 UUID다.
    미지정·조회 실패는 None — 세션은 음성 없이 열리고(자막 폴백) 통화 자체를
    막지 않는다. 여기서 새 세션을 여는 이유는 `_accumulate`와 같다 — 이 경로는
    요청 세션 밖(SSE·배경)에서도 불린다.
    """
    from sqlalchemy import select

    from app.db.session import AsyncSessionLocal
    from app.models.character.character import Character
    from app.models.media.voice import Voice

    try:
        async with AsyncSessionLocal() as db:
            row = await db.execute(
                select(Voice.voice_set)
                .join(Character, Character.voice_id == Voice.id)
                .where(Character.id == character_id)
            )
            return row.scalar_one_or_none()
    except Exception:  # noqa: BLE001 — 매핑 조회 실패가 통화를 깨면 안 된다
        logger.warning("voice_set.lookup_failed character=%s", character_id, exc_info=True)
        return None


#: 게스트가 통화할 때 캐릭터가 부르는 이름.
GUEST_DISPLAY_NAME = "게스트"


async def _display_name_for(member_id: int) -> str | None:
    """캐릭터가 이 사람을 부를 이름(회원 닉네임).

    정본은 `member.nickname` 이다. 비어 있으면 None — chat-svc 는 그때 자기 기본 이름을
    쓴다. 가입 직후 프로필을 아직 안 받은 회원이 여기 걸린다.

    `_voice_set_for` 와 같은 이유로 세션을 새로 연다 — 이 경로는 요청 세션 밖
    (SSE·배경)에서도 불린다.
    """
    from sqlalchemy import select

    from app.db.session import AsyncSessionLocal
    from app.models.member.member import Member

    try:
        async with AsyncSessionLocal() as db:
            row = (
                await db.execute(
                    select(Member.nickname, Member.status).where(Member.id == member_id)
                )
            ).one_or_none()
    except Exception:  # noqa: BLE001 — 이름 조회 실패가 통화를 깨면 안 된다
        logger.warning("display_name.lookup_failed member=%s", member_id, exc_info=True)
        return None
    if row is None:
        return None
    nickname, status = row
    name = (nickname or "").strip()
    if name:
        return name
    # 게스트는 아직 이름을 준 적이 없다. 그렇다고 chat-svc 기본 이름("차성우")으로
    # 떨어지면 남의 이름으로 불리므로, 게스트라고 밝히는 편이 낫다.
    return GUEST_DISPLAY_NAME if status == "guest" else None


async def _open_run(
    member_id: int,
    ledger_character_id: int,
    character_uid: uuid.UUID,
    *,
    prefix: str,
) -> str | None:
    """열린 run 을 찾거나, journey 상태로 고른 챕터로 새로 연다.

    **챕터 이름을 조립하지 않는다.** 캐릭터마다 명명이 다르고(`FIRST_MEETING_CAFE` vs
    `PARK_SERA_FIRST_MEETING_CLUB`) 콘텐츠 개정 때마다 바뀐다. chat-svc 가 내려준
    상태만 보고 고른다.
    """
    rest = _rest()
    if not rest.configured:
        logger.info("%s.skip base=%s", prefix, rest.configured)
        return None

    chapter = None
    try:
        res = await rest.get(rest.journey_path(str(character_uid)), member_id=member_id)
        if res is None:
            return None
        if res.status_code != 200:
            logger.info(
                "%s.journey_unusable status=%s character_uid=%s",
                prefix,
                res.status_code,
                character_uid,
            )
            return None

        chapters = res.json().get("chapters") or []
        for ch in chapters:
            run_id = ch.get("activeRunId")
            if not run_id:
                continue
            # 열려 있다고 다 쓸 수 있는 게 아니다. 턴을 다 쓴 run 은 RESOLVING 으로
            # 넘어가 대사를 더 못 받는다.
            if await _is_usable(member_id, run_id):
                return run_id
            logger.info("%s.run_exhausted run=%s → 정산", prefix, run_id)
            await _accumulate(
                member_id,
                ledger_character_id,
                run_id,
                await _finalize_raw(member_id, run_id),
            )
            break

        # 열린 run 이 없다(또는 방금 정산했다). 어느 챕터를 열지는 **우리가 정한다**
        # (ADR-0017) — 예전에는 chat-svc journey 의 카드 상태에서 골랐는데, 진행의
        # 정본이 이쪽으로 오면서 우리 단계와 우리 카탈로그 사본으로 푼다.
        next_chapter = await _next_chapter(member_id, ledger_character_id)
        if next_chapter is None:
            logger.info(
                "%s.no_openable_chapter character_uid=%s", prefix, character_uid
            )
            return None
        chapter = next_chapter.chapter_uid

        # 조상은 게이트 챕터에만 실린다(`_next_chapter` 참조) — 통화에 실으면 저쪽이 400 이다.
        session_body: dict[str, object] = {
            "voiceSet": await _voice_set_for(ledger_character_id),
            "userDisplayName": await _display_name_for(member_id),
        }
        if next_chapter.carryover_from_run_id is not None:
            session_body["carryoverFromRunId"] = next_chapter.carryover_from_run_id

        res = await rest.post(
            rest.session_path(str(character_uid), chapter),
            member_id=member_id,
            extra_headers={"Idempotency-Key": uuid.uuid4().hex},
            # voiceSet: 캐릭터→성우 매핑(voice.voice_set)을 해석해 run에 pin시킨다.
            # 매핑의 정본은 우리 DB고, chat-svc는 이 값을 발화 접수(set)에 그대로
            # 나른다. None이면 그 run은 음성 없이(자막만) 돈다.
            #
            # userDisplayName: 캐릭터가 이 사람을 부를 이름. 이것도 정본은 우리
            # DB(member.nickname)이고 chat-svc는 run에 pin만 한다. None이면 저쪽이
            # 기본 이름을 쓴다 — 지금까지 모든 사용자가 그 기본 이름으로 불렸다.
            #
            # 첫 마디(turn 0)는 보내지 않는다. 정본은 chat-svc 챕터 콘텐츠
            # (`chapterDefinition.opening`)이고 저쪽이 run 을 열 때 스스로 pin 한다 —
            # 우리 `character_stage.opening_line` 은 폐기 예정 읽기 전용 컬럼이다.
            json=session_body,
        )
        if res is None or res.status_code not in (200, 201):
            status = res.status_code if res is not None else None
            logger.warning("%s.session status=%s chapter=%s", prefix, status, chapter)
            return None
        body = res.json()
        run_id = body.get("runId") or (body.get("run") or {}).get("runId")
        if run_id is None:
            logger.warning("%s.session_no_run keys=%s", prefix, list(body))
            return None
        # 새로 연 판의 시작 4축을 적어 둔다. 이게 없으면 끝날 때 성과를 못 구한다.
        await _remember_base(member_id, ledger_character_id, run_id)
        return run_id
    except Exception:  # noqa: BLE001
        logger.warning("%s.session_failed chapter=%s", prefix, chapter, exc_info=True)
        return None


async def _accumulate(
    member_id: int, character_id: int, run_id: str, body: dict | None
) -> None:
    """정산 하나를 반영한다 — 호감도 누적과 단계 상승을 한 트랜잭션에서.

    여기서 세션을 새로 연다. 이 경로들(배경 정산 · 턴 소진 감지)은 요청 세션이
    없거나 이미 커밋된 뒤라, 부르는 쪽 세션에 얹으면 안 된다.

    `run_id` 로 원장을 거치므로 같은 판을 두 번 반영하지 않는다(ADR-0017) — 이 경로와
    `end_call` 이 같은 run 을 정산할 창이 실재한다.
    """
    if not body:
        return
    from app.db.session import AsyncSessionLocal
    from app.services.character import chapter_catalog

    axes = (body.get("relationship") or {}).get("axes") or None
    passed = (body.get("settlement") or {}).get("outcome") == "PASS"
    try:
        async with AsyncSessionLocal() as db:
            stage = await relationship.get_stage(
                db, member_id=member_id, character_id=character_id
            )
            chapter = await chapter_catalog.chapter_for_stage(db, character_id, stage)
            if chapter is None:
                logger.warning(
                    "affinity.no_chapter member=%s character=%s stage=%s",
                    member_id, character_id, stage,
                )
                return
            applied = await relationship.apply_settlement(
                db,
                member_id=member_id,
                character_id=character_id,
                run_id=run_id,
                chapter_uid=chapter.chapter_uid,
                passed=passed,
                axes=axes,
            )
            await db.commit()
        logger.info(
            "settlement.applied member=%s character=%s run=%s passed=%s new=%s",
            member_id, character_id, run_id, passed, applied,
        )
    except Exception:  # noqa: BLE001 — 정산 반영 실패가 통화를 깨면 안 된다
        logger.warning("affinity.settle_failed member=%s run=%s", member_id, run_id, exc_info=True)


async def _remember_base(member_id: int, character_id: int, run_id: str) -> None:
    """판이 열렸다. 시작 4축을 적어 둔다. 끝날 때 이 값을 빼서 성과를 구한다."""
    rest = _rest()
    if not rest.configured:
        return
    from app.db.session import AsyncSessionLocal

    try:
        res = await rest.get(ChatSvcRest.run_path(run_id), member_id=member_id)
        if res is None or res.status_code != 200:
            return
        axes = (res.json().get("relationship") or {}).get("axes") or {}
        if not axes:
            return
        async with AsyncSessionLocal() as db:
            await relationship.start_run(
                db, member_id=member_id, character_id=character_id, axes=axes
            )
            await db.commit()
    except Exception:  # noqa: BLE001
        logger.warning("affinity.base_failed run=%s", run_id, exc_info=True)


# ─────────────────────── 턴을 다 쓴 판의 정산 ───────────────────────
#
# 챕터는 10턴이고(chat-svc `CHAPTER_TURN_LIMIT`), 마지막 턴의 대사가 다 나가면
# 그 판은 더 받을 게 없다. 그때 `/finalize` 를 불러야 PASS/FAIL 이 확정되고 다음
# 챕터가 열린다 — 안 부르면 판이 RESOLVING 에 갇혀 다음 대화가 시작되지 않는다.
#
# **기다리지 않는다.** 정산은 4축 평가라 수십 초가 걸리는데, 사용자는 마지막 대사를
# 바로 봐야 한다. 배경으로 돌리고 대사는 즉시 돌려준다.
#
# 중복 방지는 (member_id, character_id) 키의 프로세스 지역 레지스트리로 한다.
# 이건 최적화일 뿐 정합성의 경계가 아니다 — 정본은 chat-svc 의 정산 멱등성이다.
_finalizes: dict[tuple[int, int], asyncio.Task] = {}


def schedule_finalize(
    member_id: int, character_id: int | None, run_id: str, *, turn_no: int | None = None
) -> None:
    """턴을 다 쓴 판을 배경에서 정산한다. 이미 도는 게 있으면 아무것도 안 한다.

    `character_id` 가 없으면 중복을 막을 키가 없어 예약하지 않는다. 그래도 손해는
    없다 — 다음 `ensure_run` 이 닫힌 판을 보고 정산한다(그쪽이 복구 운전자다).
    """
    if character_id is None:
        return
    key = (member_id, character_id)
    running = _finalizes.get(key)
    if running is not None and not running.done():
        return
    logger.info(
        "chat_svc.finalize_scheduled run=%s turn=%s", run_id, turn_no if turn_no else "-"
    )
    task = asyncio.create_task(
        _finalize_exhausted(member_id, character_id, run_id, turn_no)
    )
    task.add_done_callback(_reap(_finalizes, key, "finalize_task"))
    _finalizes[key] = task


async def await_finalize(member_id: int, character_id: int) -> None:
    """이 사람·이 캐릭터의 배경 정산이 돌고 있으면 끝날 때까지 기다린다.

    새 판을 열기 전에 불러야 한다. 정산이 끝나야 journey 가 다음 챕터를 열어 준다.
    """
    running = _finalizes.get((member_id, character_id))
    if running is not None and not running.done():
        try:
            await running
        except Exception:  # noqa: BLE001 — 정산 실패가 새 판을 막으면 안 된다
            pass


async def _finalize_exhausted(
    member_id: int, character_id: int, run_id: str, turn_no: int | None
) -> None:
    """정말 다 쓴 판인지 확인하고 정산한다.

    호출부는 대사 하나만 보고 부르므로 여기서 한 번 더 본다. `chapter.turnLimit` 과
    맞춰 보는 이유는 턴 예산이 chat-svc 코드 소유라 앱이 알 수 없기 때문이다.
    """
    try:
        body = await _run_body(member_id, run_id)
        if body is None:
            logger.info("chat_svc.finalize_skip_unreadable run=%s", run_id)
            return

        limit = (body.get("chapter") or {}).get("turnLimit")
        remaining = _remaining_turns(body)
        exhausted = (
            (turn_no is not None and isinstance(limit, int) and turn_no >= limit)
            or remaining == 0
            or not _run_usable(body)
        )
        if not exhausted:
            logger.info(
                "chat_svc.finalize_skip_active run=%s turn=%s/%s remaining=%s",
                run_id, turn_no, limit, remaining,
            )
            return

        body = await _finalize_raw(member_id, run_id)
        logger.info("chat_svc.finalize_done run=%s ok=%s", run_id, bool(body))
        await _accumulate(member_id, character_id, run_id, body)
    except Exception:  # noqa: BLE001 — 배경 실패는 로그만. 다음 ensure_run 이 복구한다.
        logger.warning("chat_svc.finalize_failed run=%s", run_id, exc_info=True)


async def _run_body(
    member_id: int, run_id: str, *, timeout: float | None = None
) -> dict | None:
    """run 스냅샷 한 번. 대사와 남은 턴을 같은 응답에서 읽으려고 한 곳으로 모았다."""
    res = await _rest().get(
        ChatSvcRest.run_path(run_id), member_id=member_id, timeout=timeout
    )
    if res is None or res.status_code != 200:
        return None
    return res.json()


def _character_lines(body: dict | None) -> list[str]:
    """run 스냅샷에서 캐릭터 대사만. 순수 투영이라 네트워크를 타지 않는다."""
    if not body:
        return []
    return [
        m.get("text", "")
        for m in (body.get("messages") or [])
        if m.get("role") == "character" and (m.get("turnNo") or 0) > 0
    ]


def _remaining_turns(body: dict | None) -> int | None:
    """남은 턴. 모르면 None — 0 과 구분해야 한다."""
    if not body:
        return None
    value = (body.get("turn") or {}).get("remaining")
    return value if isinstance(value, int) else None


def _run_usable(body: dict | None) -> bool:
    """이 run 이 대사를 더 받을 수 있는가. 모르면 그렇다고 본다.

    `_is_usable` 과 같은 판단을 스냅샷 하나로 한다 — 폴링 도중 조회를 두 번 하면
    그 사이에 커밋된 대사를 놓친다.
    """
    if body is None:
        return True
    if (body.get("chapter") or {}).get("status") != "ACTIVE":
        return False
    remaining = _remaining_turns(body)
    return remaining is None or remaining > 0


async def send_turn(
    member_id: int,
    run_id: str,
    text: str,
    *,
    character_id: int | None = None,
    tts_client_id: str | None = None,
) -> list[str] | None:
    """한 턴을 보내고 캐릭터 대사를 받는다. 실패하면 None(호출부가 명시적인 오류로 처리).

    `character_id` 는 턴을 다 쓴 판을 배경에서 정산할 때 중복을 막는 키로 쓴다.
    안 주면 정산 예약만 건너뛰고 대사는 그대로 돌려준다 — 다음 `ensure_run` 이
    복구 운전자다.
    """
    rest = _rest()
    if not rest.configured:
        return None

    payload: dict = {"clientMessageId": uuid.uuid4().hex, "userMessage": text}
    if tts_client_id:
        # capability 다. 로그에 남기지 않는다.
        payload["ttsClientId"] = tts_client_id

    settings = get_settings()
    # 턴 경로는 조회까지 전부 45초 예산으로 돈다 — 예전의 턴 전용 클라이언트와 같다.
    turn_timeout = settings.chat_svc_turn_timeout_seconds
    try:
        # 보내기 **전에** 지금까지 몇 마디 했는지 세어 둔다.
        #
        # 이게 없으면 보낸 직후 첫 조회에서 바로 답을 집는데, 그때 있는 마지막
        # 대사는 아직 **직전 턴의 답**이다. 매 턴 한 박자씩 밀려서 "내가 쓴 말과
        # 상관없는 답"이 나온다.
        before = len(
            _character_lines(await _run_body(member_id, run_id, timeout=turn_timeout))
        )

        res = await rest.post(
            ChatSvcRest.run_path(run_id, "messages"),
            member_id=member_id,
            json=payload,
            timeout=turn_timeout,
        )
        if res is None or res.status_code != 202:
            status = res.status_code if res is not None else None
            logger.warning("chat_svc.turn status=%s", status)
            return None

        # 202 는 접수일 뿐이다. 대사가 **늘어날 때까지** 기다린다.
        deadline = turn_timeout
        # 간격이 곧 낭비다 — 대사가 이미 있는데 다음 조회까지 기다린 시간.
        # 짧게 시작해 점점 늘린다.
        waited, step = 0.0, 0.15
        while waited < deadline:
            await asyncio.sleep(step)
            waited += step
            step = min(step * 1.4, 0.6)

            body = await _run_body(member_id, run_id, timeout=turn_timeout)
            lines = _character_lines(body)

            # **대사를 먼저 본다.** 마지막 턴은 대사를 커밋하는 그 순간 판이
            # RESOLVING 으로 넘어간다. run 상태를 먼저 물으면 방금 커밋된 그
            # 대사를 "닫힌 판"이라는 이유로 버리고 오류로 처리하게 된다.
            if len(lines) > before:
                logger.info("chat_svc.turn_ok waited=%.1fs", waited)
                # 턴을 다 썼으면 지금 정산을 걸어 둔다. 기다리지는 않는다 —
                # 사용자는 마지막 대사를 바로 봐야 한다.
                if _remaining_turns(body) == 0:
                    schedule_finalize(member_id, character_id, run_id)
                # 이번 턴에 새로 생긴 것만 돌려준다(여러 문장일 수 있다).
                return lines[before:]

            # 새 대사가 없을 때만 판이 닫혔는지 본다. 닫혔으면 더 기다려도
            # 늘어나지 않는다 — 바로 폴백하고 다음 요청에서 새 판을 연다.
            if not _run_usable(body):
                logger.info("chat_svc.turn_run_closed run=%s waited=%.1fs", run_id, waited)
                schedule_finalize(member_id, character_id, run_id)
                return None
    except Exception:  # noqa: BLE001
        logger.warning("chat_svc.turn_failed run=%s", run_id, exc_info=True)
    else:
        logger.warning("chat_svc.turn_timeout run=%s", run_id)
    return None
