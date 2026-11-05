"""통화 클립을 LLM 으로 고른다 — 말하기 전(reaction)·말한 뒤(followup) 두 자리.

무드(good/bad)만 보고 무작위로 뽑으면 "시험 붙었어!"에 고개를 젓는(head_shake) 일이
실제로 생긴다. 클립마다 한글 제목·설명과 트리거 태그가 이미 달려 있으니(character_clip,
character_clip_trigger) 그걸 후보 목록으로 주고 고르게 한다.

ADR-0012 가 트리거 매칭을 버린 이유는 "상황 태그와 클립 트리거의 어휘가 달라 문자열
매칭이 어긋난다"였다. 어휘가 달라도 의미로 고르는 건 LLM 이 잘하는 일이라, 같은 데이터를
다른 방식으로 다시 쓴다.

실패·타임아웃 때는 강한 감정 신호만 보수적인 규칙으로 복구한다. 평범한 말은 none 을
유지하고, 감정 클립이 필수인 기존 경로(`allow_none=False`)만 예전처럼 무작위로 떨어진다.
공급자 장애가 곧 "감정 없음"이 되어 욕설에도 화면이 멈추는 일은 없어야 한다.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
import random
import re
from collections import deque
import time
from typing import Any, Sequence

from functools import lru_cache

from app.config import get_settings
from app.services.character import clip_taxonomy
from app.services.character_chat.llm.client import (
    SystemOneChoiceClient,
    build_clip_pick_llm_client,
)
from app.services.character_chat.llm.types import ChatCompletionRequest, ChatMessage

logger = logging.getLogger(__name__)

#: AI 가 내린 결정만 모아 두는 자리. `dokilabs.ai` 로 걸러 보면 어떤 판단들이
#: 화면에 나갔는지 한눈에 따라갈 수 있다.
decision = logging.getLogger("dokilabs.ai")

#: 이 요청에서 방금 내린 판단 — 어떤 모델이, 어떤 순위·확률로, 몇 ms 만에 골랐나.
#: 라우트가 dev 응답에 실어 브라우저에서 바로 볼 수 있게 한다(운영 응답에는 싣지 않는다).
#: 로그(CloudWatch)를 볼 수 없는 자리에서도 "정말 jev 가 골랐나"를 확인하려고 둔다.
last_trace: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "clip_pick_last_trace", default=None
)


def _model_label(client: Any) -> str:
    return str(getattr(client, "model", "") or "")


def _provider_label(client: Any) -> str:
    return str(getattr(client, "provider", "") or "")


def _status_code(exc: BaseException) -> int | None:
    """공급자 HTTP 상태 코드. 감싼 예외에 없으면 원인 예외(SDK 오류)에서 찾는다."""
    code = getattr(exc, "provider_status_code", None)
    if isinstance(code, int):
        return code
    cause = exc.__cause__
    code = getattr(cause, "status_code", None)
    if isinstance(code, int):
        return code
    return None


def _safe_message(exc: BaseException, limit: int) -> str:
    """예외 메시지와 공급자 응답 앞부분. 줄바꿈을 공백으로 바꾸고 `limit` 자로 자른다.

    프롬프트(대사)는 예외에 담기지 않는다. 공급자가 오류 본문에 입력을 되비추는 경우가
    있어도 앞부분만 남도록 길이를 묶는다.
    """
    parts = [str(exc)]
    detail = getattr(exc, "provider_detail", None)
    if detail:
        parts.append(str(detail))
    elif exc.__cause__ is not None:
        parts.append(f"{type(exc.__cause__).__name__}: {exc.__cause__}")
    text = " ".join(" | ".join(part for part in parts if part).split())
    return text[:limit] or "-"


class _OutcomeWindow:
    """역할별 클립 선택 결과를 일정 간격으로 묶어 `clip_pick.outcome` 한 줄씩 남긴다.

    - `total`: 모델을 실제로 부른 횟수(후보 하나·맥락 없음·모델 미설정은 세지 않는다).
    - `failed`: 그중 호출이 실패한(타임아웃·공급자 오류) 횟수.
    - `fallback`: 모델 답 대신 규칙·무작위로 고른 클립을 내보낸 횟수. 실패 뒤 규칙
      복구·무작위와 목록 밖 답(`clip_pick.invalid`)이 여기 든다.

    배경 태스크를 따로 두지 않는다. 다음 선택이 들어올 때 구간이 지났으면 그때 남긴다 —
    그래서 통화가 없으면 마지막 구간은 다음 통화가 올 때까지 늦게 나간다.
    """

    def __init__(self) -> None:
        self._started: float | None = None
        self._counts: dict[str, list[int]] = {}

    def note(
        self, role: str, *, failed: bool, fallback: bool, interval: float,
        now: float | None = None,
    ) -> None:
        now = time.monotonic() if now is None else now
        if self._started is None:
            self._started = now
        elif now - self._started >= interval:
            self.flush()
            self._started = now
        counts = self._counts.setdefault(role, [0, 0, 0])
        counts[0] += 1
        counts[1] += int(failed)
        counts[2] += int(fallback)

    def flush(self) -> None:
        for role, (total, failed, fallback) in sorted(self._counts.items()):
            logger.info(
                "clip_pick.outcome role=%s total=%d failed=%d fallback=%d",
                role, total, failed, fallback,
            )
        self._counts.clear()


_outcomes = _OutcomeWindow()


def _note_outcome(role: str, *, failed: bool = False, fallback: bool = False) -> None:
    settings = get_settings()
    if getattr(settings, "clip_pick_failure_detail_enabled", False):
        _outcomes.note(
            role, failed=failed, fallback=fallback,
            interval=getattr(settings, "clip_pick_outcome_interval_seconds", 300.0),
        )


@lru_cache
def _client():
    # 턴마다 두 번 부르므로 클라이언트를 매번 새로 만들지 않는다.
    # Settings 는 해시가 안 되므로 인자로 받지 않는다(무인자 캐시 — 기존 관례와 동일).
    return build_clip_pick_llm_client(get_settings())

_ROLE_GUIDE = {
    "reaction": "캐릭터가 대답하기 직전에 보일 반응이다. 방금 들어온 유저의 말에 반응한다.",
    # 판단 기준은 **캐릭터가 방금 한 말**이다. 후보마다 '이럴 때' 가 붙어 있으니
    # 지금 발화가 어느 상황인지 먼저 판단하고 거기 맞는 것을 고른다.
    "followup": (
        "캐릭터가 말을 마친 뒤 짓는 몸짓이다. 방금 한 말의 감정과 상황에 맞아야 한다.\n"
        "각 후보의 '이럴 때' 설명과 지금 발화를 대조해서 가장 맞는 것 하나를 고른다.\n"
        "말투가 가장 강한 단서다 — 웃고 있으면 웃는 몸짓, 삐졌으면 삐진 몸짓."
    ),
}


# 후보 목록이 같으면 프롬프트도 같다. (캐릭터·단계·무드·역할) 조합이 최대 수십 개라
# 매 턴 문자열을 다시 조립할 이유가 없다. 후보 자체가 캐시되므로(clip.call_clips) 여기서는
# clip_key 순서만 키로 잡으면 충분하다.
_PROMPT_CACHE: dict[tuple[str, tuple[str, ...]], str] = {}


# 모델 호출 자체가 실패했을 때만 쓰는 보수적인 안전망이다. 정상 응답의 `none`은 아래
# 규칙을 거치지 않는다. 단어 하나만으로 미묘한 몸짓까지 지어내지 않고, 화면이 멈췄다고
# 느껴질 만큼 명확한 감정만 복구한다. 각 튜플의 뒤쪽은 우선순위다.
_FAILURE_FALLBACK_RULES: tuple[tuple[re.Pattern[str], tuple[str, ...]], ...] = (
    (
        re.compile(r"시발|씨발|지랄|닥쳐|꺼져|개새끼|병신|좆|모욕|무례|불쾌|거슬|화가\s*나|화났|짜증"),
        ("angry", "displeased", "stern", "disgust", "stop_palm", "cross_arms_x"),
    ),
    (
        re.compile(r"죽여|죽인다|해칠|가만\s*안\s*둬|위협|무서|두려|겁나|겁이\s*나"),
        ("fear", "wary", "stern", "angry", "worried"),
    ),
    (
        re.compile(r"슬프|상처|서운|실망|눈물|울고|울었|헤어|마음이\s*아"),
        ("sad", "hurt", "disappointed", "sigh", "pity", "sympathy", "worried"),
    ),
    (
        re.compile(r"미안|죄송|사과할|잘못했|내\s*잘못"),
        ("apology", "sorry", "sad", "scratch_head", "sheepish"),
    ),
    (
        re.compile(r"깜짝|놀랐|놀라워|말도\s*안\s*돼|진짜[?!]|정말[?!]"),
        ("surprised", "surprise_good", "head_tilt"),
    ),
    (
        re.compile(r"부끄|수줍|쑥스럽|민망|얼굴이\s*빨"),
        ("embarrassed", "shy", "scratch_head", "sheepish"),
    ),
    (
        re.compile(r"축하|해냈|합격|성공|최고|기뻐|행복|신나|너무\s*좋|사랑해|고마워"),
        ("happy", "joy", "clap", "cheer", "touched", "grateful", "big_laugh", "smile"),
    ),
    (
        re.compile(r"아프|다쳤|괜찮아[?？]|걱정돼|걱정했|힘들었|안타까"),
        ("worried", "sick", "pity", "sympathy", "cheer_up", "head_pat"),
    ),
)


def _failure_fallback(
    candidates: Sequence[dict[str, Any]], context: str
) -> dict[str, Any] | None:
    """공급자 장애 때만, 명확한 감정과 일치하는 실제 후보를 하나 고른다."""

    by_base: dict[str, dict[str, Any]] = {}
    for candidate in candidates:
        base = clip_taxonomy.base_key(str(candidate.get("clip_key") or ""))
        by_base.setdefault(base, candidate)

    for pattern, preferred_keys in _FAILURE_FALLBACK_RULES:
        if pattern.search(context):
            return next((by_base[key] for key in preferred_keys if key in by_base), None)
    return None


def _system_prompt(
    role: str,
    *,
    allow_none: bool = False,
    candidates: Sequence[dict[str, Any]],
    with_judgment: bool = True,
) -> str:
    # allow_none·with_judgment 가 프롬프트 문구를 바꾸므로 캐시 키에도 들어가야 한다.
    cache_key = (
        role, allow_none, with_judgment,
        tuple(str(c.get("clip_key")) for c in candidates),
    )
    cached = _PROMPT_CACHE.get(cache_key)
    if cached is not None:
        return cached
    prompt = _build_system_prompt(
        role, candidates, allow_none=allow_none, with_judgment=with_judgment
    )
    _PROMPT_CACHE[cache_key] = prompt
    return prompt


def _build_system_prompt(
    role: str,
    candidates: Sequence[dict[str, Any]],
    *,
    allow_none: bool = False,
    with_judgment: bool = True,
) -> str:
    lines = [
        *_instruction_lines(role),
        "",
        "어울리는 순서대로 셋을 아래 형식 그대로 답한다:",
        # 판단문은 로그용이다. 출력이 그만큼 늘어 느려지므로 평소엔 빼고 쓴다.
        "판단: <방금 말의 감정과 상황을 한 문장으로>" if with_judgment else None,
        "1위: <key>",
        "2위: <key>",
        "3위: <key>",
        "",
        # **점수를 묻지 않는다.** 예전에는 후보마다 0~100 을 매기게 했는데, 후보가
        # 32개라 32번의 채점을 시키고 결과는 3개만 썼다. 그 무게가 꼬리로 나타나
        # p90 1.61초 · 최대 2.51초까지 튀었고, 제한 2.5초를 넘기는 순간 행동이
        # 통째로 사라졌다(조용히 none 이 된다). 순위만 물으면 최대 0.99초로 꼬리가
        # 사라진다 — 12회 측정에서 단 한 번도 1초를 넘지 않았다.
        #
        # 역설적으로 대안도 더 많이 온다. 채점을 시키면 모델이 1위만 답하고 마는
        # 일이 생기는데(평균 1.7줄), 순위만 물으면 셋을 꼬박 채운다(2.1줄).
        # 형식 오류도 12회 중 1회에서 0회가 됐다.
        #
        # 잃는 것은 '1위를 또 써도 되는가' 를 점수 차로 가리는 일뿐이다. 그건
        # recent·banned 목록으로도 판단할 수 있다(_apply_rules).
        "순위는 그 몸짓을 실제로 화면에 내보냈을 때 자연스러운 순서다.",
        "어색하거나 어긋나는 것은 아예 넣지 마라 — 셋을 억지로 채우지 않아도 된다.",
    ]
    if allow_none:
        lines.append("딱 맞는 몸짓이 하나도 없는 평범한 말이면 `1위: none` 한 줄만 쓴다.")
    lines += ["", "후보:"]
    for clip in candidates:
        key = str(clip.get("clip_key") or "")
        lines.append("- " + " | ".join([key, _describe(clip)]))
    return "\n".join(line for line in lines if line is not None)


def _instruction_lines(role: str) -> list[str]:
    """무엇을 보고 고르는지 — 글로 답하는 모델과 jev 가 같이 쓴다."""
    return [
        "너는 영상통화 캐릭터의 몸짓을 고르는 선택기다.",
        _ROLE_GUIDE.get(role, ""),
        "",
        "키워드 매칭이 아니라 **말의 속뜻**으로 판단한다. 반어·능청·돌려 말하기를 그대로",
        "믿지 마라 — '뭐야 그게' 는 화가 아니라 웃음일 수 있고, '괜찮아요' 가 서운함일 수 있다.",
    ]


def _describe(clip: dict[str, Any]) -> str:
    """후보 한 줄에서 key 를 뺀 나머지: 제목 | 밝음/어두움 | 설명 | 이럴 때."""
    title = str(clip.get("title") or "")
    when = str(clip.get("use_when") or "")
    desc = str(clip.get("description") or "")
    mood = str(clip.get("mood") or "")
    parts = [title]
    if mood:
        parts.append({"good": "밝음", "bad": "어두움"}.get(mood, mood))
    if desc and desc != when:
        parts.append(desc)
    if when:
        parts.append(f"이럴 때: {when}")
    return " | ".join(parts)


# ── jev(선택지 확률) ─────────────────────────────────────────────────────
#
# jev 는 "1위: key" 를 쓰지 않고 선택지마다 확률을 준다. 같은 지침과 같은 후보 설명을
# 선택지로 주고, 확률 순으로 순위를 만들어 아래 규칙(_apply_rules)에 그대로 넘긴다.
#
#   지침(역할·속뜻)        → instructions   (출력 형식 줄은 뺀다 — jev 는 글을 안 쓴다)
#   후보 한 줄             → criteria[key]
#   allow_none 일 때        → criteria["none"] (맨 뒤에 둔다)
#   유저 말 + 캐릭터 말     → state
#
# 평가(evals/clip_pick, 2026-10-12): 대화 100건에서 1위가 받아들일 만한 몸짓 90건,
# 감정이 있는 대화 84/86, p90 0.90초. 약점은 평범한 말에도 가벼운 몸짓을 붙이는 것
# (가만히가 정답인 14건 중 3건만 none).

_NONE_CRITERION = "딱 맞는 몸짓이 하나도 없는 평범한 말이면 몸짓 없이 가만히 있는다."


def _choice_question(
    role: str, candidates: Sequence[dict[str, Any]], *, allow_none: bool
) -> tuple[str, dict[str, str]]:
    instructions = "\n".join(_instruction_lines(role)).strip()
    criteria = {str(c.get("clip_key") or ""): _describe(c) for c in candidates}
    criteria.pop("", None)
    if allow_none:
        criteria["none"] = _NONE_CRITERION
    return instructions, criteria


def _rank_probabilities(
    probabilities: dict[str, float], *, min_prob: float
) -> list[tuple[str, float]]:
    """확률 → 상위 3개 순위. 1위가 none 이면 none 하나만(글 모델의 `1위: none` 과 같다)."""
    ordered = sorted(probabilities.items(), key=lambda kv: -kv[1])
    if not ordered:
        return []
    ranked = [(k, p) for k, p in ordered if p >= min_prob][:3] or ordered[:1]
    if ranked[0][0] == "none":
        return [ranked[0]]
    return ranked


def _parse_ranked(
    raw: str, by_key: dict[str, dict[str, Any]]
) -> tuple[str, list[tuple[str, float]]]:
    """글 모델의 답 → (판단문, 순위)."""
    raw = raw.strip()
    # "판단: …" + "1위/2위/3위: key 점수" 형식. 판단문은 로그에 남길 진짜 근거다.
    judgment = ""
    ranked: list[tuple[str, float]] = []
    for line in raw.splitlines():
        line = line.strip().strip("\"'`")
        if line.startswith("판단:"):
            judgment = line.removeprefix("판단:").strip()
            continue
        m = re.match(r"^[1-3]위\s*[:.]?\s*(\S+)\s*[: ]\s*(-?\d+(?:\.\d+)?)", line)
        if m:
            ranked.append((m.group(1).strip("\"'`"), float(m.group(2))))
    # 점수가 안 붙은 형태도 받아 준다("1위: giggle").
    if not ranked:
        for line in raw.splitlines():
            m = re.match(r"^[1-3]위\s*[:.]?\s*(\S+)", line.strip())
            if m:
                ranked.append((m.group(1).strip("\"'`"), 0.0))
    if not ranked:
        # 형식이 깨졌다 — 출력 어딘가의 아는 키(또는 none)를 줍는다.
        tokens = raw.replace("|", " ").split()
        found = next((t for t in tokens if t in by_key or t.lower() == "none"), raw[:40])
        ranked = [(found, 0.0)]
    return judgment, ranked


async def pick_clip(
    candidates: Sequence[dict[str, Any]],
    *,
    role: str,
    context: str,
    rng: random.Random,
    allow_none: bool = False,
    recent: Sequence[str] = (),
    banned: Sequence[str] = (),
) -> dict[str, Any] | None:
    """후보 중 하나.

    모델은 상위 3개를 점수와 함께 돌려주고, **무엇을 쓸지는 규칙이 정한다** —
    1위가 압도적이면 최근에 썼든 말든 1위, 아니면 최근에 쓴 것을 건너뛰고
    다음 순위로 내려간다. 다 걸러지면 None 이라 호출부가 말하기로 떨어진다.

    `recent` 는 최근에 쓴 키(압도적이면 뒤집힌다), `banned` 는 무슨 일이 있어도
    쓰지 않을 키(같은 몸짓 연속 상한)다.

    `allow_none` 이 켜져 있으면 모델이 "딱 맞는 게 없다"고 판단할 수 있고,
    그때도 None 이다. 꺼져 있으면 예전처럼 항상 하나를 돌려준다.
    """
    if not candidates:
            return None
    fallback = rng.choice(list(candidates))
    fb_key = str(fallback.get("clip_key"))

    if len(candidates) == 1:
        decision.info("ai.clip_pick role=%s chose=%s(후보가 하나뿐)", role, fb_key)
        return fallback
    if not (context or "").strip():
        if allow_none:
            decision.info("ai.clip_pick role=%s chose=none(볼 맥락 없음)", role)
            return None
        decision.info("ai.clip_pick role=%s chose=%s(무작위 — 볼 맥락 없음)", role, fb_key)
        return fallback

    settings = get_settings()
    client = _client()
    if client is None:
        decision.info("ai.clip_pick role=%s chose=%s(무작위 — 모델 미설정)", role, fb_key)
        return fallback

    started = time.perf_counter()
    is_choice = isinstance(client, SystemOneChoiceClient)
    try:
        if is_choice:
            instructions, criteria = _choice_question(role, candidates, allow_none=allow_none)
            probabilities = await asyncio.wait_for(
                client.choose(
                    state=context.strip(), instructions=instructions, criteria=criteria
                ),
                timeout=settings.clip_pick_timeout_seconds,
            )
        else:
            completion = await asyncio.wait_for(
                client.complete(
                    ChatCompletionRequest(
                        messages=[
                            ChatMessage(
                                role="system",
                                content=_system_prompt(
                                    role,
                                    allow_none=allow_none,
                                    candidates=candidates,
                                    with_judgment=settings.clip_pick_judgment,
                                ),
                            ),
                            ChatMessage(role="user", content=context.strip()),
                        ],
                        temperature=0.0,
                    )
                ),
                timeout=settings.clip_pick_timeout_seconds,
            )
    except Exception as exc:  # 타임아웃·공급자 오류 — 강한 감정만 안전하게 복구한다
        if getattr(settings, "clip_pick_failure_detail_enabled", False):
            logger.warning(
                "clip_pick.failed role=%s error=%s provider=%s model=%s status=%s detail=%s",
                role, type(exc).__name__, _provider_label(client), _model_label(client),
                _status_code(exc), _safe_message(exc, 200),
            )
        else:
            logger.warning("clip_pick.failed role=%s error=%s", role, type(exc).__name__)
        last_trace.set({
            "model": _model_label(client),
            "protocol": "systemone" if is_choice else "chat",
            "failed": type(exc).__name__,
            "elapsed_ms": round((time.perf_counter() - started) * 1000),
        })
        if allow_none:
            recovered = _failure_fallback(candidates, context)
            if recovered is not None:
                recovered_key = str(recovered.get("clip_key"))
                decision.info(
                    "ai.clip_pick role=%s chose=%s(규칙 폴백 — %s)",
                    role,
                    recovered_key,
                    type(exc).__name__,
                )
                _note_outcome(role, failed=True, fallback=True)
                return recovered
            decision.info(
                "ai.clip_pick role=%s chose=none(%s — 강한 감정 신호 없음)",
                role,
                type(exc).__name__,
            )
            _note_outcome(role, failed=True)
            return None
        decision.info("ai.clip_pick role=%s chose=%s(무작위 — %s)",
                      role, fb_key, type(exc).__name__)
        _note_outcome(role, failed=True, fallback=True)
        return fallback

    elapsed_ms = (time.perf_counter() - started) * 1000
    by_key = {str(c.get("clip_key")): c for c in candidates}
    if is_choice:
        # 확률이 점수 자리에 들어간다. _apply_rules 는 점수를 보지 않으므로 로그에만 쓰인다.
        judgment = ""
        ranked = _rank_probabilities(probabilities, min_prob=settings.clip_pick_min_prob)
    else:
        judgment, ranked = _parse_ranked(completion.content or "", by_key)

    # 목록 밖 키는 버린다. 같은 키가 두 번 오면 높은 쪽만.
    seen_keys: set[str] = set()
    clean: list[tuple[str, float]] = []
    for key, score in ranked:
        low = key.lower()
        if low in ("none", "없음"):
            key, low = "none", "none"
        if key != "none" and key not in by_key:
            continue
        if low in seen_keys:
            continue
        seen_keys.add(low)
        clean.append((key, score))
    ranked = clean or [(fb_key, 0.0)]
    picked = _apply_rules(ranked, recent=recent, banned=banned)
    last_trace.set({
        "model": _model_label(client),
        "protocol": "systemone" if is_choice else "chat",
        "ranked": [[k, round(float(sc), 4)] for k, sc in ranked],
        "picked": picked,
        "elapsed_ms": round(elapsed_ms),
    })

    if allow_none and picked.lower() in ("none", "없음"):
        decision.info(
            "ai.clip_pick role=%s chose=none(말하기 영상) | 판단: %s | 발화: %s",
            role,
            judgment[:120] or "평범한 말",
            context.strip().splitlines()[-1].removeprefix("캐릭터가 방금 한 말: ")[:100],
        )
        _note_outcome(role)
        return None

    # 무엇을 보고 무엇을 골랐는지 한 줄로 남긴다.
    #
    # 이 선택은 화면에 그대로 나가는데 근거가 프롬프트 안에만 있어서, 이상한 몸짓이
    # 나왔을 때 되짚을 방법이 없었다. 후보 수·맥락·고른 값·걸린 시간을 같이 남긴다.
    # 맥락은 캐릭터 대사라 길다 — 앞부분만 남긴다.
    chosen_key = picked if picked in by_key else fb_key
    decision.info(
        "ai.clip_pick role=%s 후보순위=%s | 판단: %s | 발화: %s",
        role,
        " > ".join(f"{k}:{sc:g}" for k, sc in ranked),
        judgment[:120] or "-",
        context.strip().splitlines()[-1].removeprefix("캐릭터가 방금 한 말: ")[:100],
    )

    if picked in by_key:
        # 순위를 그대로 얹어 돌려준다 — 무엇을 쓸지는 규칙 계층이 정한다.
        _note_outcome(role)
        return {**by_key[picked], "_ranked": ranked}

    logger.info("clip_pick.invalid role=%s picked=%r", role, picked[:40])
    _note_outcome(role, fallback=True)
    return fallback


# ── 같은 몸짓 반복 막기 ────────────────────────────────────────────────
#
# 같은 클립이 세 턴 내리 나오면 영상이 멈춘 것처럼 보인다. 그래서 연속으로
# `_REPEAT_LIMIT` 번 나온 클립은 **다음 턴 후보에서 뺀다.** 뺐더니 고를 게
# 없으면 호출부가 말하기 연출로 떨어진다 — 억지로 같은 걸 또 트는 것보다 낫다.
#
# 통화가 끝나면 잊어도 되는 정보라 메모리에 둔다. 회원·캐릭터마다 마지막에
# 무엇이 몇 번 연속 나왔는지만 기억한다.
_REPEAT_LIMIT = 3
#: 회원·캐릭터마다 최근에 쓴 키. 왼쪽이 가장 최근이다.
_history: dict[tuple[int, int], deque[str]] = {}


def _hist(member_id: int | None, character_id: int) -> deque[str]:
    return _history.setdefault((member_id or 0, character_id), deque(maxlen=8))


def repeat_banned(member_id: int | None, character_id: int) -> list[str]:
    """무슨 일이 있어도 쓰지 않을 키. 같은 몸짓이 `_REPEAT_LIMIT` 번 내리 나온 경우다.

    이건 압도적 점수로도 못 넘는다 — 네 번째로 같은 걸 트는 건 어떤 근거로도
    화면이 멈춘 것처럼 보인다.
    """
    h = _hist(member_id, character_id)
    if len(h) >= _REPEAT_LIMIT and len(set(list(h)[:_REPEAT_LIMIT])) == 1:
        return [h[0]]
    return []


def recent_picks(member_id: int | None, character_id: int) -> list[str]:
    """"이전에 나왔다"로 칠 키들. 점수가 압도적이면 이건 뒤집힌다."""
    return list(_hist(member_id, character_id))[:RECENT_WINDOW]


def note_pick(member_id: int | None, character_id: int, clip_key: str | None) -> None:
    """무엇을 골랐는지 기록한다."""
    h = _hist(member_id, character_id)
    if clip_key is None:
        # 말하기로 떨어진 턴은 흐름을 끊는다 — 다음 턴은 뭐든 쓸 수 있다.
        h.clear()
        return
    h.appendleft(clip_key)


def forget(member_id: int | None, character_id: int) -> None:
    """새 통화. 지난 통화의 이력을 들고 가지 않는다."""
    _history.pop((member_id or 0, character_id), None)


# ── 순위 중 무엇을 쓸지 정하는 규칙 ─────────────────────────────────────
#
# 모델은 상위 3개를 순서대로 준다. 그중 무엇을 쓸지는 여기서 정한다.
#
#   대안(2·3위)이 없다  → 1위가 유일한 답이므로 반복이어도 쓴다
#   대안이 있다          → 최근에 쓴 것은 건너뛰고 다음 순위
#   전부 걸러졌다        → None (호출부가 말하기로 떨어진다)
#
# 연속 상한(banned)은 어느 경우에도 못 넘는다.
#: **지금은 쓰이지 않는다.** 프롬프트가 채점을 요구하지 않게 바뀌면서(후보 32개를
#: 하나씩 채점시키는 무게가 응답 꼬리로 나타나 제한 2.5초를 넘겼다) 점수가 전부
#: 0 으로 들어온다. 아래 실측은 채점을 되살릴 때를 위해 남긴다 — 근거를 다시
#: 만들려면 대사 40건을 또 채점시켜야 한다.
#:
#: 1위를 무조건 쓰는 최소 점수차(0~100 척도).
#:
#: 실측으로 정했다. 실제 대사 40건에 대해 1위와 2위를 같은 심판에게 따로
#: 채점시켰더니 간격에 따라 2위의 쓸모가 뚜렷하게 갈렸다:
#:
#:     간격  0~9   2위 '좋음' 100%   ← 2위도 멀쩡하다. 내려가도 된다
#:     간격 10~14  2위 '좋음'  82%
#:     간격 15~19  2위 '좋음'  38%   ← 여기서 무너진다
#:
#: 15 아래에서는 2위가 1위와 비슷하게 자연스러우니 반복을 피해 내려가는 게 이득이고,
#: 15 이상이면 1위가 실제로 유일한 답에 가까워서 반복이어도 그걸 쓰는 게 낫다.
#: 이 값에서 '압도적' 판정은 40건 중 13건(32%) 정도 나온다.
DOMINANT_GAP = 15.0
#: 최근 몇 턴 안에 쓴 것을 "이전에 나왔다"로 볼지.
RECENT_WINDOW = 2


def _apply_rules(
    ranked: Sequence[tuple[str, float]],
    *,
    recent: Sequence[str] = (),
    banned: Sequence[str] = (),
) -> str:
    """순위 + 최근 이력 → 실제로 쓸 key ('none' 이면 말하기).

    **점수를 더 이상 쓰지 않는다.** 프롬프트가 채점을 요구하지 않으므로 여기 오는
    점수는 전부 0 이고, 예전의 '1위가 압도적이면 반복도 허용' 판정은 성립하지
    않는다(0 - 0 은 절대 DOMINANT_GAP 을 넘지 못해 언제나 거짓이 된다).

    대신 **대안이 있느냐**로 가른다. 2·3위가 있으면 최근에 쓴 것을 피해 내려가고,
    1위밖에 없으면 그게 유일한 답이므로 반복이라도 쓴다. 연속 상한(banned)만은
    어느 경우에도 못 넘는다 — 같은 몸짓을 네 번 연속 트는 건 어떤 근거로도 안 된다.
    """
    if not ranked:
        return "none"
    recent_set, banned_set = set(recent), set(banned)

    top_key, _ = ranked[0]
    if top_key == "none":
        return "none"

    # 대안이 없으면 1위가 유일한 답이다. 반복이어도 쓴다(상한은 예외).
    alternatives = [k for k, _ in ranked[1:] if k != "none"]
    if not alternatives and top_key not in banned_set:
        return top_key

    for key, _ in ranked:
        if key == "none":
            break
        if key in banned_set or key in recent_set:
            continue
        return key
    return "none"
