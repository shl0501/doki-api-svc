"""chat-svc 위임 — 관계 진행의 정본을 chat-svc 에 둔다.

chat-svc 는 챕터 3장(친해지기 → 썸타기 → 고백하기)을 돌리고 그 끝에서 **결정론으로**
정산한다. 우리 `member_character.stage` 와 같은 축이고, 판정은 저쪽이 훨씬 정교하다
(증거 누적 · 4축 평가 · `ChapterJudge`). 그래서 정본을 저쪽에 넘기고 이쪽은 미러로 둔다.

> ⚠️ ADR-0015 와 어긋난다. 그 ADR 은 `member_character.stage` 를 "권위 있는 현재값"으로
> 정했는데, 이 모듈은 chat-svc 의 journey 를 정본으로 삼고 그 값을 받아 적는다.
> ADR 을 갱신할지 결정이 필요하다.

**캐릭터 매핑이 비어 있으면 아무것도 하지 않는다.** chat-svc 에는 지금 한서윤·왕다경만
있고 우리 캐릭터는 콘텐츠가 저작되지 않았다. 매핑이 없는 캐릭터는 예전처럼 로컬 값으로
돈다 — 연결부만 미리 세워 두고, 콘텐츠가 생기면 표에 한 줄 추가하면 붙는다.
"""

from __future__ import annotations

import logging

import httpx

from app.config import get_settings
from app.services.character import relationship

logger = logging.getLogger(__name__)

#: backend2 character.id -> chat-svc characterId.
#:
#: **정본은 `character.chat_character_id` 컬럼이다.** 이 표는 그 컬럼이 생기기 전의
#: 매핑이고, 아직 백필되지 않은 환경을 위한 폴백으로만 남아 있다. 새 캐릭터를 위임할
#: 때는 컬럼에 넣지 여기에 줄을 늘리지 않는다.
CHARACTER_MAP: dict[int, str] = {
    2: "lee-seoyeon",
    5: "lee-haeun",
    6: "han-somin",
}

#: 우리 stage(0..3) → 그 단계에 도전하는 chat-svc 챕터. 슬롯 순서가 같아 그대로 대응된다.
#: stage 0·1 은 아직 1장을 못 깼다는 뜻이라 둘 다 첫 챕터다.
def chapter_for(character_id: int, stage: int, slug: str | None = None) -> str | None:
    slug = slug or slug_for(character_id)
    if slug is None:
        return None
    kind = ("MEET", "MEET", "DATE", "CONFESS")[min(max(stage, 0), 3)]
    return f"{slug.upper().replace('-', '_')}_{kind}"

#: 챕터를 몇 장 깼는가 = 우리 stage. chat-svc 도 3장이라 그대로 대응된다.
_PASSED = "PASSED"


def slug_for(character_id: int) -> str | None:
    return CHARACTER_MAP.get(character_id)


async def journey_stage(
    member_id: int, character_id: int, slug: str | None = None
) -> int | None:
    """chat-svc 가 보는 이 사람의 진행 단계. 위임 대상이 아니거나 실패하면 None.

    None 은 "모른다"이지 "0단계"가 아니다. 호출부는 이 둘을 구분해야 한다 —
    통신 한 번 실패한 걸 '아무 진전 없음'으로 읽으면 멀쩡한 진행이 사라진다.
    """
    slug = slug or slug_for(character_id)
    if slug is None:
        return None

    settings = get_settings()
    base = (settings.chat_svc_base_url or "").strip()
    if not base:
        return None

    url = f"{base.rstrip('/')}/v1/me/characters/{slug}/journey"
    headers = {
        # chat-svc 는 브라우저 토큰을 받지 않는다. Platform(=우리)이 신원을 보증한다.
        "X-User-Id": str(member_id),
        "X-RQC-Internal-Token": settings.chat_svc_internal_token,
    }
    try:
        async with httpx.AsyncClient(timeout=settings.chat_svc_timeout_seconds) as client:
            res = await client.get(url, headers=headers)
        if res.status_code != 200:
            logger.warning("chat_svc.journey status=%s character=%s", res.status_code, slug)
            return None
        chapters = res.json().get("chapters") or []
    except Exception:  # noqa: BLE001 — 정산 조회 실패가 화면을 깨면 안 된다
        logger.warning("chat_svc.journey_failed character=%s", slug, exc_info=True)
        return None

    return sum(1 for c in chapters if c.get("status") == _PASSED)


# ─────────────────────────── 대화 위임 ───────────────────────────
#
# 대사 생성도 chat-svc 가 한다. backend2 는 Platform 자리에서 신원을 보증하고
# 결과를 앱 계약(SendMessageResult)에 맞춰 돌려주기만 한다.
#
# chat-svc 는 202 로 접수만 하고 대사는 비동기로 완성된다. 앱은 지금 동기 응답을
# 기대하므로 여기서 완성될 때까지 기다린다 — SSE 를 앱까지 끌어오는 건 앱 계약을
# 바꾸는 일이라 별개다.

import asyncio
import uuid
from dataclasses import dataclass


def _headers(member_id: int) -> dict[str, str]:
    return {
        "X-User-Id": str(member_id),
        "X-RQC-Internal-Token": get_settings().chat_svc_internal_token,
        "Content-Type": "application/json",
    }


def _base() -> str | None:
    base = (get_settings().chat_svc_base_url or "").strip()
    return base.rstrip("/") if base else None



async def _is_usable(client: httpx.AsyncClient, member_id: int, run_id: str) -> bool:
    """이 run 이 아직 대사를 받을 수 있는가. 모르면 그렇다고 본다."""
    try:
        res = await client.get(f"{base_or_empty()}/v1/runs/{run_id}", headers=_headers(member_id))
    except Exception:  # noqa: BLE001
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
    next_chapter_id: str | None = None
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
    settlement = body.get("settlement") or {}
    return Settlement(
        passed=(settlement.get("outcome") == "PASS"),
        axes=(body.get("relationship") or {}).get("axes") or None,
        reason_codes=tuple(settlement.get("reasonCodes") or ()),
        next_chapter_id=body.get("unlockedChapterId"),
        # 정산 전용 finalize 는 이 키를 안 보낸다. 옛 응답과 섞여도 되도록 읽기는 한다.
        dialogue=body.get("characterDialogue"),
    )


async def _finalize(member_id: int, run_id: str) -> dict | None:
    """4축만 필요한 자리(배경 정산)를 위한 얇은 겉면."""
    body = await _finalize_raw(member_id, run_id)
    return (body.get("relationship") or {}).get("axes") if body else None


async def _finalize_raw(member_id: int, run_id: str) -> dict | None:
    """턴을 다 쓴 run 을 정산한다.

    chat-svc 는 여기서 4축을 평가해 챕터를 PASSED/FAILED 로 확정한다. 이걸 안 부르면
    챕터가 RESOLVING 에 머물러 **다음 run 을 열 수도, 단계가 오를 수도 없다.**
    미션 성공이 단계로 이어지는 지점이 바로 여기다.
    """
    # 넘겨받은 client 를 쓰지 않는다. 정산은 4축 평가라 수십 초가 걸리는데
    # ensure_run 의 client 는 조회용 3초짜리다.
    try:
        async with httpx.AsyncClient(
            timeout=get_settings().chat_svc_turn_timeout_seconds
        ) as slow:
            res = await slow.post(
                f"{base_or_empty()}/v1/runs/{run_id}/finalize",
                headers=_headers(member_id),
                json={"clientActionId": uuid.uuid4().hex},
            )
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


def base_or_empty() -> str:
    return _base() or ""


async def active_run(member_id: int, character_id: int) -> str | None:
    """이 사람의 진행 중인 판. 없으면 None."""
    base, slug = _base(), slug_for(character_id)
    if not (base and slug):
        return None
    try:
        async with httpx.AsyncClient(timeout=get_settings().chat_svc_timeout_seconds) as client:
            res = await client.get(
                f"{base}/v1/me/characters/{slug}/journey", headers=_headers(member_id)
            )
        if res.status_code != 200:
            return None
        return next(
            (c["activeRunId"] for c in (res.json().get("chapters") or []) if c.get("activeRunId")),
            None,
        )
    except Exception:  # noqa: BLE001 — 못 찾으면 판정을 못 할 뿐이다
        logger.warning("chat_svc.active_run_failed character=%s", character_id, exc_info=True)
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

#: (member_id, character_id) -> 진행 중인 정산 작업.
_resets: dict[tuple[int, int], asyncio.Task] = {}


def reset_for_new_call(
    member_id: int, character_id: int, slug: str | None = None
) -> None:
    """새 통화가 시작됐다. 진행 중인 챕터 run 을 접는다. 실패해도 통화는 진행된다."""
    if (slug or slug_for(character_id)) is None:
        return
    key = (member_id, character_id)
    running = _resets.get(key)
    if running is not None and not running.done():
        return
    _resets[key] = asyncio.create_task(_close_active_run(member_id, character_id))


async def _close_active_run(member_id: int, character_id: int) -> None:
    base, slug = _base(), slug_for(character_id)
    if not (base and slug):
        return
    try:
        async with httpx.AsyncClient(timeout=get_settings().chat_svc_timeout_seconds) as client:
            res = await client.get(
                f"{base}/v1/me/characters/{slug}/journey", headers=_headers(member_id)
            )
            if res.status_code != 200:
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
            got = await client.get(f"{base}/v1/runs/{run_id}", headers=_headers(member_id))
            used = ((got.json().get("turn") or {}).get("used") or 0) if got.status_code == 200 else 1
    except Exception:  # noqa: BLE001
        logger.warning("chat_svc.reset_lookup_failed character=%s", character_id, exc_info=True)
        return

    # 한 마디도 안 한 run 은 이미 새 판이다. 접으면 멀쩡한 판을 실패로 만든다.
    if used == 0:
        return
    logger.info("chat_svc.reset run=%s used=%s → 정산", run_id, used)
    await _accumulate(member_id, character_id, await _finalize(member_id, run_id))


async def ensure_run(
    member_id: int, character_id: int, stage: int, slug: str | None = None
) -> str | None:
    """이 사람의 진행 중인 run. 없으면 지금 단계에 맞는 챕터로 연다.

    journey 의 `activeRunId` 를 먼저 본다 — 열린 run 이 있는데 새로 만들면 409 다.
    """
    # 새 통화가 지난 판을 접는 중이면 끝날 때까지 기다린다. 안 기다리면 접히는
    # 도중의 run 을 집어서 첫 마디가 지난 판에 들어간다.
    pending = _resets.get((member_id, character_id))
    if pending is not None and not pending.done():
        try:
            await pending
        except Exception:  # noqa: BLE001
            pass

    # 턴을 다 써서 배경 정산이 걸린 판이 있으면 그것도 기다린다.
    await await_finalize(member_id, character_id)

    base, slug = _base(), slug or slug_for(character_id)
    chapter = chapter_for(character_id, stage, slug)
    if not (base and slug and chapter):
        logger.info("chat_svc.skip base=%s slug=%s chapter=%s", bool(base), slug, chapter)
        return None

    try:
        async with httpx.AsyncClient(timeout=get_settings().chat_svc_timeout_seconds) as client:
            res = await client.get(
                f"{base}/v1/me/characters/{slug}/journey", headers=_headers(member_id)
            )
            if res.status_code == 200:
                chapters = res.json().get("chapters") or []
                for ch in chapters:
                    run_id = ch.get("activeRunId")
                    if not run_id:
                        continue
                    # **열려 있다고 다 쓸 수 있는 게 아니다.** 턴을 다 쓴 run 은
                    # RESOLVING 으로 넘어가 대사를 더 못 받는다. 그대로 재사용하면
                    # 매 턴 202 만 받고 답은 영영 안 온다(45초 뒤 폴백).
                    if await _is_usable(client, member_id, run_id):
                        return run_id
                    logger.info("chat_svc.run_exhausted run=%s → 정산", run_id)
                    await _accumulate(member_id, character_id, await _finalize(member_id, run_id))
                    break

                # 열린 run 이 없다(또는 방금 정산했다). 지금 단계에 맞는 챕터를 연다.
                # 방금 정산한 경우 journey 가 바뀌었으므로 다시 읽는다.
                got = await client.get(
                    f"{base}/v1/me/characters/{slug}/journey", headers=_headers(member_id)
                )
                if got.status_code == 200:
                    chapters = got.json().get("chapters") or []
                states = {c.get("chapterId"): c.get("status") for c in chapters}
                # FAILED 는 다시 도전할 수 있다 — 재시도가 이 게임의 기본이다.
                # LOCKED·PASSED 만 못 연다.
                if states.get(chapter) in ("LOCKED", "PASSED"):
                    nxt = next(
                        (
                            c["chapterId"]
                            for c in chapters
                            if c.get("status") in ("AVAILABLE", "IN_PROGRESS", "FAILED")
                        ),
                        None,
                    )
                    logger.info(
                        "chat_svc.chapter_unavailable want=%s status=%s → %s",
                        chapter, states.get(chapter), nxt,
                    )
                    if nxt is None:
                        return None
                    chapter = nxt

            res = await client.post(
                f"{base}/v1/me/characters/{slug}/chapters/{chapter}/session",
                headers={**_headers(member_id), "Idempotency-Key": uuid.uuid4().hex},
                json={},
            )
        if res.status_code not in (200, 201):
            logger.warning(
                "chat_svc.session status=%s chapter=%s body=%s",
                res.status_code, chapter, res.text[:200],
            )
            return None
        body = res.json()
        run_id = body.get("runId") or (body.get("run") or {}).get("runId")
        if run_id is None:
            logger.warning("chat_svc.session_no_run keys=%s", list(body))
            return None
        # 새로 연 판의 시작 4축을 적어 둔다. 이게 없으면 끝날 때 성과를 못 구한다.
        await _remember_base(member_id, character_id, run_id)
        return run_id
    except Exception:  # noqa: BLE001
        logger.warning("chat_svc.session_failed chapter=%s", chapter, exc_info=True)
        return None


#: 열 수 있는 챕터 상태. FAILED 는 재도전할 수 있다 — 재시도가 이 게임의 기본이다.
_OPENABLE = ("AVAILABLE", "IN_PROGRESS", "FAILED")


def pick_chapter(chapters: list[dict]) -> str | None:
    """journey 응답에서 지금 열 수 있는 첫 챕터. 없으면 None.

    챕터 ID 는 캐릭터마다 명명이 다르다(FIRST_MEETING_CAFE vs
    WANG_FIRST_MEETING_NIGHT_STORE). 이름을 조립하지 말고 상태만 본다.
    """
    return next((c["chapterId"] for c in chapters if c.get("status") in _OPENABLE), None)


async def ensure_run_for_stream(member_id: int, character_id: int, slug: str) -> str | None:
    """대화 SSE 가 쓸 run. 없으면 journey 상태로 고른 챕터로 연다.

    `ensure_run` 과 갈라져 있는 이유는 두 가지다. 첫째, 매핑을 인자로 받는다 —
    스트림은 `character.chat_character_id` 원장을 보고 오지 CHARACTER_MAP 을 보지
    않는다. 둘째, 우리 stage 로 챕터 이름을 조립하지 않는다. 통화 흐름은 단계와
    챕터가 1:1 이라는 가정 위에 서 있지만, 스트림은 chat-svc 가 이미 판단해 둔
    journey 상태를 그대로 따른다.
    """
    # 배경 정산이 돌고 있으면 끝나기를 기다린다. 정산이 끝나야 journey 가 다음
    # 챕터를 열어 준다 — 안 기다리면 방금 깬 챕터를 다시 여는 판이 된다.
    await await_finalize(member_id, character_id)

    base = _base()
    if not (base and slug):
        logger.info("chat_stream.skip base=%s slug=%s", bool(base), slug)
        return None

    chapter = None
    try:
        async with httpx.AsyncClient(timeout=get_settings().chat_svc_timeout_seconds) as client:
            res = await client.get(
                f"{base}/v1/me/characters/{slug}/journey", headers=_headers(member_id)
            )
            if res.status_code != 200:
                logger.info(
                    "chat_stream.journey_unusable status=%s slug=%s", res.status_code, slug
                )
                return None

            chapters = res.json().get("chapters") or []
            for ch in chapters:
                run_id = ch.get("activeRunId")
                if not run_id:
                    continue
                # 열려 있다고 다 쓸 수 있는 게 아니다. 턴을 다 쓴 run 은 RESOLVING 으로
                # 넘어가 대사를 더 못 받는다.
                if await _is_usable(client, member_id, run_id):
                    return run_id
                logger.info("chat_stream.run_exhausted run=%s → 정산", run_id)
                await _accumulate(member_id, character_id, await _finalize(member_id, run_id))
                break

            # 열린 run 이 없다(또는 방금 정산했다). 정산했다면 journey 가 바뀌었으므로
            # 다시 읽는다.
            got = await client.get(
                f"{base}/v1/me/characters/{slug}/journey", headers=_headers(member_id)
            )
            if got.status_code == 200:
                chapters = got.json().get("chapters") or []
            chapter = pick_chapter(chapters)
            if chapter is None:
                logger.info("chat_stream.no_openable_chapter slug=%s", slug)
                return None

            res = await client.post(
                f"{base}/v1/me/characters/{slug}/chapters/{chapter}/session",
                headers={**_headers(member_id), "Idempotency-Key": uuid.uuid4().hex},
                json={},
            )
        if res.status_code not in (200, 201):
            logger.warning(
                "chat_stream.session status=%s chapter=%s", res.status_code, chapter
            )
            return None
        body = res.json()
        run_id = body.get("runId") or (body.get("run") or {}).get("runId")
        if run_id is None:
            logger.warning("chat_stream.session_no_run keys=%s", list(body))
            return None
        # 새로 연 판의 시작 4축을 적어 둔다. 이게 없으면 끝날 때 성과를 못 구한다.
        await _remember_base(member_id, character_id, run_id)
        return run_id
    except Exception:  # noqa: BLE001
        logger.warning("chat_stream.session_failed chapter=%s", chapter, exc_info=True)
        return None


async def _accumulate(member_id: int, character_id: int, axes: dict | None) -> None:
    """판의 성과를 누적 호감도에 더한다.

    여기서 세션을 새로 연다. 이 경로들(배경 정산 · 턴 소진 감지)은 요청 세션이
    없거나 이미 커밋된 뒤라, 부르는 쪽 세션에 얹으면 안 된다.
    """
    if not axes:
        return
    from app.db.session import AsyncSessionLocal

    try:
        async with AsyncSessionLocal() as db:
            total = await relationship.settle_run(
                db, member_id=member_id, character_id=character_id, axes=axes
            )
            await db.commit()
        if total is not None:
            logger.info("affinity.settled member=%s character=%s → %s", member_id, character_id, total)
    except Exception:  # noqa: BLE001 — 호감도 누적 실패가 통화를 깨면 안 된다
        logger.warning("affinity.settle_failed member=%s", member_id, exc_info=True)


async def _remember_base(member_id: int, character_id: int, run_id: str) -> None:
    """판이 열렸다. 시작 4축을 적어 둔다. 끝날 때 이 값을 빼서 성과를 구한다."""
    base = _base()
    if not base:
        return
    from app.db.session import AsyncSessionLocal

    try:
        async with httpx.AsyncClient(timeout=get_settings().chat_svc_timeout_seconds) as client:
            res = await client.get(f"{base}/v1/runs/{run_id}", headers=_headers(member_id))
        if res.status_code != 200:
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
    _finalizes[key] = asyncio.create_task(
        _finalize_exhausted(member_id, character_id, run_id, turn_no)
    )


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
        async with httpx.AsyncClient(timeout=get_settings().chat_svc_timeout_seconds) as client:
            body = await _run_body(client, member_id, run_id)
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

        axes = await _finalize(member_id, run_id)
        logger.info("chat_svc.finalize_done run=%s axes=%s", run_id, bool(axes))
        await _accumulate(member_id, character_id, axes)
    except Exception:  # noqa: BLE001 — 배경 실패는 로그만. 다음 ensure_run 이 복구한다.
        logger.warning("chat_svc.finalize_failed run=%s", run_id, exc_info=True)


async def _run_body(client: httpx.AsyncClient, member_id: int, run_id: str) -> dict | None:
    """run 스냅샷 한 번. 대사와 남은 턴을 같은 응답에서 읽으려고 한 곳으로 모았다."""
    try:
        res = await client.get(f"{base_or_empty()}/v1/runs/{run_id}", headers=_headers(member_id))
    except Exception:  # noqa: BLE001
        return None
    if res.status_code != 200:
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
    """한 턴을 보내고 캐릭터 대사를 받는다. 실패하면 None(호출부가 로컬로 폴백).

    `character_id` 는 턴을 다 쓴 판을 배경에서 정산할 때 중복을 막는 키로 쓴다.
    안 주면 정산 예약만 건너뛰고 대사는 그대로 돌려준다 — 다음 `ensure_run` 이
    복구 운전자다.
    """
    base = _base()
    if not base:
        return None

    payload: dict = {"clientMessageId": uuid.uuid4().hex, "userMessage": text}
    if tts_client_id:
        # capability 다. 로그에 남기지 않는다.
        payload["ttsClientId"] = tts_client_id

    settings = get_settings()
    try:
        async with httpx.AsyncClient(timeout=settings.chat_svc_turn_timeout_seconds) as client:
            # 보내기 **전에** 지금까지 몇 마디 했는지 세어 둔다.
            #
            # 이게 없으면 보낸 직후 첫 조회에서 바로 답을 집는데, 그때 있는 마지막
            # 대사는 아직 **직전 턴의 답**이다. 매 턴 한 박자씩 밀려서 "내가 쓴 말과
            # 상관없는 답"이 나온다.
            before = len(_character_lines(await _run_body(client, member_id, run_id)))

            res = await client.post(
                f"{base}/v1/runs/{run_id}/messages", headers=_headers(member_id), json=payload
            )
            if res.status_code != 202:
                logger.warning("chat_svc.turn status=%s", res.status_code)
                return None

            # 202 는 접수일 뿐이다. 대사가 **늘어날 때까지** 기다린다.
            deadline = settings.chat_svc_turn_timeout_seconds
            # 간격이 곧 낭비다 — 대사가 이미 있는데 다음 조회까지 기다린 시간.
            # 짧게 시작해 점점 늘린다.
            waited, step = 0.0, 0.15
            while waited < deadline:
                await asyncio.sleep(step)
                waited += step
                step = min(step * 1.4, 0.6)

                body = await _run_body(client, member_id, run_id)
                lines = _character_lines(body)

                # **대사를 먼저 본다.** 마지막 턴은 대사를 커밋하는 그 순간 판이
                # RESOLVING 으로 넘어간다. run 상태를 먼저 물으면 방금 커밋된 그
                # 대사를 "닫힌 판"이라는 이유로 버리고 로컬 LLM 으로 폴백하게 된다.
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
