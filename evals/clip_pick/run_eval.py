"""통화 감정 클립 선택기(clip picker) 평가 러너.

운영 경로(`POST /characters/{id}/followup-clip`)와 같은 조건으로 모델을 돌린다.

- 후보 pool: `data/call_clips.json` 에서 라우트와 같은 규칙으로 재구성한다
  (reaction → followup → action 순, 각 묶음은 clip_key 순, 유료·성인 제외,
  `clip_taxonomy.clip_mode(...) == "emotion"` 만, use_when 은 `clip_use_when`).
- 맥락: `유저: …` + `캐릭터가 방금 한 말: …` 두 줄.
- 호출: 운영 `pick_clip` 을 **그대로** 부른다(role=followup, allow_none=True,
  temperature 0, 판단문 끔). 프롬프트·파싱·`_apply_rules` 는 전부 운영 코드다.
  바꿔 끼우는 것은 두 가지뿐이다 — 모델 클라이언트(공급자·모델 선택)와 설정
  (타임아웃을 넉넉히 두어 실제 지연을 끝까지 잰다). 운영 2.5초 제한은 잰 지연으로
  다시 적용해 따로 집계한다.

사용:
    uv run python evals/clip_pick/run_eval.py --provider opencode --model jev-1.13
    uv run python evals/clip_pick/run_eval.py --provider gemini --model gemini-3.5-flash \
        --reasoning-effort none
    uv run python evals/clip_pick/run_eval.py --compare results/a.jsonl results/b.jsonl
    uv run python evals/clip_pick/run_eval.py --check      # 케이스·정답 키 검증만(호출 없음)
    uv run python evals/clip_pick/run_eval.py --cases cases_v2.jsonl --golden golden_v2.jsonl --check
                                                           # v2 세트(100개). 기본은 v1(68개)

키는 환경변수로만 읽는다(OPENCODE_API_KEY / GEMINI_API_KEY). 결과 파일에 키를 남기지 않는다.
"""

from __future__ import annotations

import argparse
import asyncio
import contextvars
import datetime as dt
import json
import os
import random
import re
import statistics
import sys
import time
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO))

# app 패키지를 import 하면 Settings 가 만들어진다. 평가에는 DB·JWT 가 필요 없으므로
# 테스트(conftest)와 같은 개발 기본값으로 검증만 통과시킨다. 이미 있는 값은 건드리지 않는다.
os.environ.setdefault("DEBUG", "true")
os.environ.setdefault("ALLOWED_HOSTS", "")

import openai  # noqa: E402

from app.services.character import clip_picker, clip_taxonomy  # noqa: E402
from app.services.character_chat.llm.client import AsyncOpenAICompatibleLLMClient  # noqa: E402

try:  # 라우트가 유저 말을 정리하는 방식(ㄷㅊ → 닥쳐 보충)도 그대로 쓴다
    from app.api.routes.characters import _clip_context_user_message  # noqa: E402
except Exception:  # pragma: no cover — 라우트 import 가 무거워 실패하면 원문 그대로
    def _clip_context_user_message(value: str) -> str:
        return value.strip()

CLIPS_PATH = REPO / "data" / "call_clips.json"
CASES_PATH = HERE / "cases.jsonl"
GOLDEN_PATH = HERE / "golden.jsonl"
RESULTS_DIR = HERE / "results"

#: 운영 제한. 넘기면 운영에서는 규칙 폴백(강한 감정만) 또는 none 이 된다.
PROD_TIMEOUT_S = 2.5

PROVIDERS = {
    "opencode": {"base_url": "https://opencode.ai/zen/v1", "key_env": "OPENCODE_API_KEY"},
    # dev·prod 가 실제로 쓰는 구성(CLIP_PICK_LLM_PROVIDER=openai, MODEL=gpt-4.1-nano).
    "openai": {"base_url": "https://api.openai.com/v1", "key_env": "OPENAI_API_KEY"},
    # 운영 Settings.gemini_base_url 기본값과 같은 Google OpenAI 호환 엔드포인트.
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "key_env": "GEMINI_API_KEY",
    },
}


# ── 데이터 ──────────────────────────────────────────────────────────────


def load_jsonl(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def build_pools() -> dict[tuple[int, int], list[dict]]:
    """(character_id, stage) → 운영 followup 라우트와 같은 후보 pool."""
    data = json.loads(CLIPS_PATH.read_text(encoding="utf-8"))
    pools: dict[tuple[int, int], list[dict]] = {}
    for s in data["sets"]:
        if s.get("status", "live") != "live":
            continue
        clips = [
            c for c in s["clips"]
            if c.get("access_tier") != "paid" and c.get("audience_rating") != "ADULT"
        ]
        pool: list[dict] = []
        seen: set[str] = set()
        for play_type in ("reaction", "followup", "action"):
            # 운영 list_clips 는 clip_key 순으로 읽는다.
            for c in sorted((c for c in clips if c["play_type"] == play_type),
                            key=lambda c: c["clip_key"]):
                key = c["clip_key"]
                if key in seen or clip_taxonomy.clip_mode(key, c.get("pick_role")) != "emotion":
                    continue
                seen.add(key)
                pool.append({
                    "clip_key": key,
                    "title": c.get("title"),
                    "description": c.get("description"),
                    "mood": c.get("mood"),
                    "pick_role": c.get("pick_role"),
                    "use_when": clip_taxonomy.clip_use_when(key, c.get("use_when")),
                })
        pools[(s["character_id"], s["stage"])] = pool
    return pools


def context_for(case: dict) -> str:
    return "\n".join([
        f"유저: {_clip_context_user_message(case['user'])}",
        f"캐릭터가 방금 한 말: {case['reply']}",
    ])


def check(cases: list[dict], golden: dict[str, dict], pools) -> list[str]:
    errors = []
    for c in cases:
        pool = pools.get((c["character_id"], c["stage"]))
        if pool is None:
            errors.append(f"{c['id']}: 세트 없음 {c['character_id']}-{c['stage']}")
            continue
        keys = {p["clip_key"] for p in pool}
        g = golden.get(c["id"])
        if g is None:
            errors.append(f"{c['id']}: 정답 없음")
            continue
        if g["best"] not in g["acceptable"]:
            errors.append(f"{c['id']}: best 가 acceptable 에 없음")
        for k in g["acceptable"]:
            if k != "none" and k not in keys:
                errors.append(f"{c['id']}: 후보에 없는 키 {k}")
    return errors


# ── 호출 ────────────────────────────────────────────────────────────────

#: 케이스마다 무엇이 오갔는지 모으는 자리. asyncio 태스크마다 따로 잡힌다.
_trace: contextvars.ContextVar[dict] = contextvars.ContextVar("clip_eval_trace")


class RateLimited(Exception):
    pass


class SystemOneClient:
    """TypeSafe System One 프로토콜(`/systemone`) 어댑터 — jev 계열 전용.

    jev 는 글을 생성하지 않는다. `state` 와 Choice 질문을 받아 **선택지마다 확률**을
    돌려준다. 그래서 chat completions(`1위: key` 텍스트)로는 부를 수 없다
    (OpenCode 가 `ModelProtocolUnsupported` 400 으로 거절한다).

    운영 프롬프트를 복사하지 않으려고, 운영 `_build_system_prompt` 가 만든 시스템
    프롬프트를 **실행 시점에 해체**해 Choice 질문으로 옮긴다.

        머리말(역할·속뜻 지침)          → instructions   (출력 형식 줄만 뺀다)
        "- key | 제목 | … | 이럴 때: …"  → criteria[key]   (후보 줄 그대로)
        allow_none 문구                  → criteria["none"] (맨 뒤 — jev 는 앞 선택지에 쏠린다)
        유저 메시지(맥락 두 줄)          → state

    돌아온 확률을 높은 순으로 운영 형식(`1위: …`)의 텍스트로 바꿔 돌려주므로, 그 뒤의
    파싱·`_apply_rules` 는 운영 코드가 그대로 처리한다. 순위에는 확률 `min_prob` 이상만
    넣는다(운영 프롬프트의 "어색한 것은 넣지 마라"에 해당). 1위가 none 이면 그 한 줄만.
    """

    _FORMAT_LINE = re.compile(r"^(어울리는 순서대로|[1-3]위:|순위는|어색하거나|딱 맞는 몸짓이)")

    def __init__(self, *, api_key: str, model: str, base_url: str, timeout_seconds: float,
                 min_prob: float = 0.05) -> None:
        import httpx

        self.model = model
        self.min_prob = min_prob
        self._url = base_url.rstrip("/") + "/systemone"
        self._http = httpx.AsyncClient(
            timeout=timeout_seconds, headers={"Authorization": f"Bearer {api_key}"}
        )

    @classmethod
    def question_from_prompt(cls, system_prompt: str) -> dict:
        head, _, tail = system_prompt.partition("\n후보:\n")
        instructions = "\n".join(
            line for line in head.splitlines() if not cls._FORMAT_LINE.match(line.strip())
        ).strip()
        none_line = next(
            (line for line in head.splitlines() if line.startswith("딱 맞는 몸짓이")), ""
        )
        criteria: dict[str, str] = {}
        for line in tail.splitlines():
            if not line.startswith("- "):
                continue
            key, _, rest = line[2:].partition(" | ")
            criteria[key.strip()] = rest.strip()
        if none_line:
            criteria["none"] = none_line.replace("`1위: none` 한 줄만 쓴다", "몸짓 없이 가만히 있는다")
        return {"type": "choice", "instructions": instructions, "criteria": criteria}

    async def complete(self, request):
        from app.services.character_chat.llm.types import ChatCompletion

        system = next(m.content for m in request.messages if m.role == "system")
        user = next(m.content for m in request.messages if m.role == "user")
        body = {"model": self.model, "state": user,
                "questions": {"clip": self.question_from_prompt(system)}}
        resp = await self._http.post(self._url, json=body)
        if resp.status_code == 429:
            raise RateLimited(resp.text[:200])
        if resp.status_code >= 400:
            raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
        data = resp.json()
        answer = data["answers"]["clip"]
        probs = sorted(answer["probabilities"].items(), key=lambda kv: -kv[1])
        ranked = [k for k, p in probs if p >= self.min_prob][:3] or [probs[0][0]]
        if ranked[0] == "none":
            ranked = ["none"]
        text = "\n".join(f"{i}위: {k}" for i, k in enumerate(ranked, 1))
        trace = _trace.get()
        trace["systemone"] = {
            "choice": answer.get("choice"),
            "confidence": answer.get("confidence"),
            "top5": [[k, round(p, 4)] for k, p in probs[:5]],
        }
        return ChatCompletion(content=text, model=data.get("model") or self.model,
                              usage=data.get("usage"))


class GoogleNativeClient:
    """Gemini 네이티브 `:generateContent` 어댑터 — OpenCode 의 gemini 계열 전용.

    OpenCode Zen 은 gemini 를 chat completions 로 받지 않는다(`ModelProtocolUnsupported`).
    메시지는 운영과 똑같이 보낸다: 시스템 프롬프트 → systemInstruction, 맥락 → user.
    운영의 `reasoning_effort=none` 은 `thinkingBudget: 0` 으로 옮긴다.
    """

    def __init__(self, *, api_key: str, model: str, base_url: str, timeout_seconds: float,
                 reasoning_effort: str | None) -> None:
        import httpx

        self.model = model
        self.reasoning_effort = reasoning_effort
        self._url = f"{base_url.rstrip('/')}/models/{model}:generateContent"
        self._http = httpx.AsyncClient(timeout=timeout_seconds, headers={"x-goog-api-key": api_key})

    async def complete(self, request):
        from app.services.character_chat.llm.types import ChatCompletion

        system = "\n".join(m.content for m in request.messages if m.role == "system")
        contents = [
            {"role": "user" if m.role == "user" else "model", "parts": [{"text": m.content}]}
            for m in request.messages if m.role != "system"
        ]
        config: dict = {}
        if request.temperature is not None:
            config["temperature"] = request.temperature
        if self.reasoning_effort == "none":
            config["thinkingConfig"] = {"thinkingBudget": 0}
        body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": contents,
                "generationConfig": config}
        resp = await self._http.post(self._url, json=body)
        if resp.status_code == 429:
            raise RateLimited(resp.text[:200])
        if resp.status_code >= 400:
            raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
        data = resp.json()
        parts = (data.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        return ChatCompletion(content=text, model=data.get("modelVersion") or self.model,
                              usage=data.get("usageMetadata"))


class Aborted(Exception):
    pass


class TracingClient:
    """모델 클라이언트를 감싸 지연·원문을 재고, 레이트리밋만 다시 시도한다.

    레이트리밋이 아닌 실패가 성공 없이 `abort_after` 번 쌓이면 나머지 호출을 하지 않는다
    (프로토콜·모델 이름 오류로 케이스 수만큼 헛호출하지 않게).
    """

    def __init__(self, inner, max_retries: int = 4, abort_after: int = 3) -> None:
        self.inner = inner
        self.model = inner.model
        self.max_retries = max_retries
        self.abort_after = abort_after
        self.successes = 0
        self.hard_failures = 0

    async def complete(self, request):
        trace = _trace.get()
        if self.successes == 0 and self.hard_failures >= self.abort_after:
            trace.setdefault("errors", []).append("aborted(앞선 호출이 모두 실패)")
            raise Aborted()
        for attempt in range(self.max_retries + 1):
            started = time.perf_counter()
            try:
                completion = await self.inner.complete(request)
            except Exception as exc:  # noqa: BLE001
                elapsed = (time.perf_counter() - started) * 1000
                cause = exc.__cause__
                rate_limited = isinstance(cause, openai.RateLimitError) or isinstance(exc, RateLimited)
                trace.setdefault("errors", []).append(
                    f"{type(cause or exc).__name__}"
                    + (f"({getattr(cause, 'status_code', '')})" if cause is not None else "")
                    + (f": {str(exc)[:160]}" if cause is None else "")
                )
                if rate_limited and attempt < self.max_retries:
                    await asyncio.sleep(2 ** attempt * 2)
                    continue
                if not rate_limited:
                    self.hard_failures += 1
                trace["latency_ms"] = elapsed
                raise
            self.successes += 1
            trace["latency_ms"] = (time.perf_counter() - started) * 1000
            trace["attempts"] = attempt + 1
            trace["raw"] = completion.content or ""
            trace["usage"] = completion.usage
            trace["served_model"] = completion.model
            return completion
        raise RuntimeError("unreachable")


_orig_apply_rules = clip_picker._apply_rules
#: 평가할 모델 클라이언트. main_async 가 정한다(운영은 진입점이 주입한다).
_EVAL_CLIENT = None


def _tracing_apply_rules(ranked, *, recent=(), banned=()):
    # 운영 파서가 정리한 순위를 그대로 기록하고, 판정은 운영 규칙에 맡긴다.
    _trace.get()["ranked"] = [k for k, _ in ranked]
    return _orig_apply_rules(ranked, recent=recent, banned=banned)


async def run_case(case: dict, pool: list[dict], sem: asyncio.Semaphore) -> dict:
    async with sem:
        trace: dict = {}
        _trace.set(trace)
        ctx = context_for(case)
        # 무작위 폴백도 케이스마다 같은 값이 나오게 고정한다.
        rng = random.Random(case["id"])
        chosen = await clip_picker.pick_clip(
            pool, client=_EVAL_CLIENT, role="followup", context=ctx, rng=rng, allow_none=True,
            recent=(), banned=(),
        )
        final = (chosen or {}).get("clip_key") or "none"
        raw = trace.get("raw")
        failed = raw is None
        ranked = trace.get("ranked") or []
        rank_lines = re.findall(r"^\s*[1-3]위", raw or "", flags=re.M)
        format_error = (not failed) and not rank_lines
        # 순위 줄은 있었지만 키가 전부 목록 밖이라 운영이 무작위로 떨어진 경우
        keys = {p["clip_key"] for p in pool}
        out_of_list = (not failed) and bool(rank_lines) and not any(
            k == "none" or k in keys for k in re.findall(r"[1-3]위\s*[:.]?\s*(\S+)", raw or "")
        )
        latency = trace.get("latency_ms")
        # 운영 2.5초 제한을 적용하면 무엇이 나갔을지
        if failed or (latency is not None and latency > PROD_TIMEOUT_S * 1000):
            fb = clip_picker._failure_fallback(pool, ctx)
            final_prod = (fb or {}).get("clip_key") or "none"
        else:
            final_prod = final
        return {
            "id": case["id"],
            "character_id": case["character_id"],
            "stage": case["stage"],
            "latency_ms": round(latency, 1) if latency is not None else None,
            "attempts": trace.get("attempts"),
            "errors": trace.get("errors", []),
            "raw": raw,
            "ranked": ranked,
            "final": final,
            "final_at_2_5s": final_prod,
            "failed": failed,
            "format_error": format_error,
            "out_of_list": out_of_list,
            "served_model": trace.get("served_model"),
            "systemone": trace.get("systemone"),
            "usage": trace.get("usage"),
        }


# ── 지표 ────────────────────────────────────────────────────────────────


def _pct(n: int, d: int) -> str:
    return f"{n / d * 100:.1f}% ({n}/{d})" if d else "-"


def _q(values: list[float], q: float) -> float:
    s = sorted(values)
    if not s:
        return float("nan")
    idx = min(len(s) - 1, max(0, round(q * (len(s) - 1))))
    return s[idx]


def metrics(rows: list[dict], golden: dict[str, dict]) -> dict:
    n = len(rows)
    m: dict = {"n": n}
    top1 = acc1 = top3 = fam = acc1_prod = 0
    tp = fp = fn = tn = 0
    for r in rows:
        g = golden[r["id"]]
        best, acc = g["best"], set(g["acceptable"])
        final = r["final"]
        top1 += final == best
        acc1 += final in acc
        acc1_prod += r["final_at_2_5s"] in acc
        fam += (final == "none") == (best == "none") and (
            final == "none" or clip_taxonomy.base_key(final) == clip_taxonomy.base_key(best)
        )
        ranked = r["ranked"] or ([final] if final else [])
        top3 += any(k in acc for k in ranked[:3])
        gold_none, pred_none = best == "none", final == "none"
        tp += gold_none and pred_none
        fp += (not gold_none) and pred_none
        fn += gold_none and not pred_none
        tn += (not gold_none) and not pred_none
    lat = [r["latency_ms"] for r in rows if r["latency_ms"] is not None and not r["failed"]]
    m.update({
        "top1_exact": (top1, n),
        "top1_family": (fam, n),
        "top1_acceptable": (acc1, n),
        "top1_acceptable_at_2_5s": (acc1_prod, n),
        "top3_hit": (top3, n),
        "none_precision": (tp, tp + fp),
        "none_recall": (tp, tp + fn),
        "confusion": {"gold_none_pred_none": tp, "gold_none_pred_emotion": fn,
                      "gold_emotion_pred_none": fp, "gold_emotion_pred_emotion": tn},
        "format_errors": sum(r["format_error"] for r in rows),
        "out_of_list": sum(r["out_of_list"] for r in rows),
        "failed_calls": sum(r["failed"] for r in rows),
        "latency_p50_ms": _q(lat, 0.5),
        "latency_p90_ms": _q(lat, 0.9),
        "latency_max_ms": max(lat) if lat else float("nan"),
        "latency_mean_ms": statistics.fmean(lat) if lat else float("nan"),
        "over_2_5s": (sum(1 for r in rows if r["failed"] or (r["latency_ms"] or 0) > PROD_TIMEOUT_S * 1000), n),
    })
    return m


METRIC_ROWS = [
    ("top1 정확 (최종 == best)", "top1_exact"),
    ("top1 감정군 일치 (변형·good/bad 무시)", "top1_family"),
    ("top1 허용 (최종 ∈ acceptable)", "top1_acceptable"),
    ("top1 허용 — 2.5초 제한 적용", "top1_acceptable_at_2_5s"),
    ("top3 적중 (순위 3개 중 허용 있음)", "top3_hit"),
    ("none 정밀도", "none_precision"),
    ("none 재현율", "none_recall"),
    ("형식 오류", "format_errors"),
    ("목록 밖 키로 무작위 폴백", "out_of_list"),
    ("호출 실패", "failed_calls"),
    ("지연 p50", "latency_p50_ms"),
    ("지연 p90", "latency_p90_ms"),
    ("지연 max", "latency_max_ms"),
    ("2.5초 초과(실패 포함)", "over_2_5s"),
]


def fmt(v) -> str:
    if isinstance(v, tuple):
        return _pct(*v)
    if isinstance(v, float):
        return "-" if v != v else f"{v / 1000:.2f}s"
    return str(v)


def summary_md(label: str, meta: dict, rows: list[dict], golden: dict, cases: dict) -> str:
    m = metrics(rows, golden)
    c = m["confusion"]
    lines = [
        f"# clip pick 평가 — {label}",
        "",
        f"- 실행: {meta['started_at']} · 공급자 `{meta['provider']}` · 모델 `{meta['model']}`"
        f" · 프로토콜 `{meta.get('protocol')}`"
        f" · reasoning_effort `{meta.get('reasoning_effort')}` · 동시성 {meta['concurrency']}",
        f"- 응답 모델(served): {sorted({r['served_model'] for r in rows if r['served_model']})}",
        f"- 케이스 {m['n']}개 · 프롬프트/파싱/규칙은 운영 `clip_picker` 그대로",
        "",
        "| 지표 | 값 |",
        "|---|---|",
    ]
    lines += [f"| {name} | {fmt(m[key])} |" for name, key in METRIC_ROWS]
    lines += [
        "",
        "## 감정 vs none 혼동표",
        "",
        "| 정답 \\ 예측 | none | 감정 |",
        "|---|---|---|",
        f"| none | {c['gold_none_pred_none']} | {c['gold_none_pred_emotion']} |",
        f"| 감정 | {c['gold_emotion_pred_none']} | {c['gold_emotion_pred_emotion']} |",
        "",
        "## 허용 밖 선택",
        "",
        "| id | 세트 | 유저 / 캐릭터 | 정답(best) | 선택 | 순위 | 지연 |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        g = golden[r["id"]]
        if r["final"] in g["acceptable"]:
            continue
        cs = cases[r["id"]]
        lines.append(
            f"| {r['id']} | {cs['character_id']}-{cs['stage']} | {cs['user']} / {cs['reply']} "
            f"| {g['best']} | **{r['final']}** | {' > '.join(r['ranked']) or '-'} "
            f"| {fmt(r['latency_ms']) if r['latency_ms'] is not None else '-'} |"
        )
    return "\n".join(lines) + "\n"


def compare_md(paths: list[Path], golden: dict) -> str:
    runs = []
    for p in paths:
        rows = load_jsonl(p)
        meta = rows[0] if rows and rows[0].get("_meta") else {}
        rows = [r for r in rows if not r.get("_meta")]
        runs.append((meta.get("model") or p.stem, metrics(rows, golden), {r["id"]: r for r in rows}))
    head = "| 지표 | " + " | ".join(name for name, _, _ in runs) + " |"
    lines = [head, "|---|" + "---|" * len(runs)]
    for name, key in METRIC_ROWS:
        lines.append(f"| {name} | " + " | ".join(fmt(m[key]) for _, m, _ in runs) + " |")
    # 케이스별로 갈린 것
    ids = sorted(set.intersection(*(set(r) for _, _, r in runs)), key=lambda i: int(i[1:]))
    diff = [i for i in ids if len({rr[i]["final"] for _, _, rr in runs}) > 1]
    lines += ["", f"선택이 갈린 케이스 {len(diff)}개", "",
              "| id | best | " + " | ".join(n for n, _, _ in runs) + " |",
              "|---|---|" + "---|" * len(runs)]
    for i in diff:
        g = golden[i]
        cells = []
        for _, _, rr in runs:
            f = rr[i]["final"]
            cells.append(f if f in g["acceptable"] else f"**{f}** ✗")
        lines.append(f"| {i} | {g['best']} | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


# ── 진입점 ──────────────────────────────────────────────────────────────


def _set_path(value: str | None, default: Path) -> Path:
    """`--cases`/`--golden` 값. 파일 이름만 주면 이 디렉터리 기준으로 찾는다."""
    if not value:
        return default
    p = Path(value)
    return p if p.is_absolute() or p.exists() else HERE / p


async def main_async(args) -> None:
    cases = load_jsonl(_set_path(args.cases, CASES_PATH))
    golden = {g["id"]: g for g in load_jsonl(_set_path(args.golden, GOLDEN_PATH))}
    pools = build_pools()
    errors = check(cases, golden, pools)
    if errors:
        raise SystemExit("케이스·정답 검증 실패:\n" + "\n".join(errors))
    if args.check:
        print(f"OK — 케이스 {len(cases)}개, 세트 {len(pools)}개")
        return
    if args.limit:
        cases = cases[: args.limit]

    preset = PROVIDERS[args.provider]
    base_url = args.base_url or preset["base_url"]
    api_key = os.environ.get(preset["key_env"])
    if not api_key:
        raise SystemExit(f"환경변수 {preset['key_env']} 가 비어 있다")

    protocol = args.protocol
    if protocol == "auto":
        if args.model.startswith("jev"):
            protocol = "systemone"
        elif args.provider == "opencode" and args.model.startswith("gemini"):
            protocol = "google"
        else:
            protocol = "chat"
    if protocol == "google":
        inner = GoogleNativeClient(api_key=api_key, model=args.model, base_url=base_url,
                                   timeout_seconds=args.timeout,
                                   reasoning_effort=args.reasoning_effort)
    elif protocol == "systemone":
        inner = SystemOneClient(api_key=api_key, model=args.model, base_url=base_url,
                                timeout_seconds=args.timeout, min_prob=args.min_prob)
    else:
        # 운영과 같은 클라이언트 클래스(재시도 0, reasoning_effort 처리 동일).
        from openai import AsyncOpenAI

        inner = AsyncOpenAICompatibleLLMClient(
            sdk=AsyncOpenAI(
                api_key=api_key, base_url=base_url, timeout=args.timeout, max_retries=0
            ),
            model=args.model,
            reasoning_effort=args.reasoning_effort,
            error_label=f"{args.provider} clip eval",
        )
    client = TracingClient(inner)
    # 모델 클라이언트와 설정만 갈아 끼운다. 프롬프트·파싱·규칙은 운영 코드 그대로.
    global _EVAL_CLIENT
    _EVAL_CLIENT = client
    clip_picker.get_settings = lambda: SimpleNamespace(
        clip_pick_judgment=False, clip_pick_timeout_seconds=args.timeout
    )
    clip_picker._apply_rules = _tracing_apply_rules

    if args.only:
        wanted = set(args.only.split(","))
        cases = [c for c in cases if c["id"] in wanted]

    sem = asyncio.Semaphore(args.concurrency)
    started_at = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    rows = await asyncio.gather(*(
        run_case(c, pools[(c["character_id"], c["stage"])], sem) for c in cases
    ))

    RESULTS_DIR.mkdir(exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", args.model)
    out = Path(args.out) if args.out else RESULTS_DIR / f"{safe}-{dt.date.today():%Y-%m-%d}.jsonl"
    meta = {"_meta": True, "provider": args.provider, "model": args.model,
            "base_url": base_url, "protocol": protocol,
            "reasoning_effort": args.reasoning_effort,
            "min_prob": args.min_prob if protocol == "systemone" else None,
            "concurrency": args.concurrency, "started_at": started_at,
            "timeout_s": args.timeout, "cases": len(rows),
            "case_set": _set_path(args.cases, CASES_PATH).name,
            "golden_set": _set_path(args.golden, GOLDEN_PATH).name}
    with open(out, "w", encoding="utf-8") as f:
        f.write(json.dumps(meta, ensure_ascii=False) + "\n")
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    md = summary_md(args.model, meta, rows, golden, {c["id"]: c for c in cases})
    out.with_suffix(".md").write_text(md, encoding="utf-8")
    print(md)
    print(f"저장: {out} / {out.with_suffix('.md')}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--provider", choices=sorted(PROVIDERS), default="opencode")
    p.add_argument("--model")
    p.add_argument("--base-url", help="프리셋 대신 쓸 OpenAI 호환 base URL")
    p.add_argument("--reasoning-effort", default=None,
                   help="운영 gemini-3.5-flash 는 none. 지정하지 않으면 보내지 않는다")
    p.add_argument("--protocol", choices=["auto", "chat", "systemone", "google"], default="auto",
                   help="auto: jev* 는 systemone(TypeSafe Choice), opencode 의 gemini* 는 google"
                        "(네이티브 generateContent), 나머지는 chat completions")
    p.add_argument("--min-prob", type=float, default=0.05,
                   help="systemone 확률을 순위로 옮길 때 넣는 최소 확률")
    p.add_argument("--concurrency", type=int, default=4)
    p.add_argument("--timeout", type=float, default=30.0,
                   help="호출 상한(초). 실제 지연을 재려고 넉넉히 둔다. 2.5초 제한은 따로 집계")
    p.add_argument("--limit", type=int, default=0, help="앞에서 N개만(디버그)")
    p.add_argument("--only", help="쉼표로 구분한 케이스 id 만(실패 건 재시도용)")
    p.add_argument("--out")
    p.add_argument("--cases", help="케이스 파일(기본 cases.jsonl — v1 68개). 예: cases_v2.jsonl")
    p.add_argument("--golden", help="정답 파일(기본 golden.jsonl). 예: golden_v2.jsonl")
    p.add_argument("--check", action="store_true", help="케이스·정답 키만 검증한다(호출 없음)")
    p.add_argument("--compare", nargs="+", metavar="RESULT_JSONL",
                   help="결과 파일 둘 이상을 나란히 비교한다")
    args = p.parse_args()
    if args.compare:
        golden = {g["id"]: g for g in load_jsonl(_set_path(args.golden, GOLDEN_PATH))}
        print(compare_md([Path(x) for x in args.compare], golden))
        return
    if not args.check and not args.model:
        p.error("--model 이 필요하다")
    asyncio.run(main_async(args))


if __name__ == "__main__":
    main()
