"""빠른 모델 후보를 하나 돌려 보고 점수와 지연을 낸다.

`python run.py <variant>` — variants.py 에 정의된 이름.

**정확히 같은 것을 골랐는가**로만 재지 않는다. 상위 모델 둘도 서로 31%만 같은 것을
고르는 일이라, 완전일치는 실력이 아니라 취향 차이를 재게 된다. 그래서 주 지표는
**수용률** — 상위 모델이 그 선택을 보고 "이게 나와도 자연스럽다"(70점 이상)고
하는 비율이다. 완전일치는 참고로만 함께 낸다.

채점 결과는 (케이스, 고른 것)으로 캐시한다. 후보 모델들이 같은 클립을 고르는 일이
잦아서, 캐시가 없으면 같은 질문을 수십 번 다시 묻게 된다.
"""

import json
import pathlib
import sys
from concurrent.futures import ThreadPoolExecutor

from core import ROOT, ask, client_for, load_dataset, parse_pick, summarize
from variants import VARIANTS

JUDGE = ("gemini", "gemini-3.1-pro-preview")
CACHE = ROOT / "judge_cache.json"
ACCEPT = 70

JUDGE_PROMPT = """너는 영상통화 캐릭터의 몸짓 선택을 채점한다.

아래 대화 끝에서 캐릭터가 방금 한 말에 대해, 제시된 몸짓을 실제로 화면에 내보냈을 때
**얼마나 자연스러운지** 0~100 으로 매겨라.

  90~100  이 대사엔 이것 말고 답이 없다
  70~89   자연스럽다. 이게 나와도 아무도 이상해하지 않는다
  50~69   무난하다. 더 나은 게 있을 수 있지만 틀리진 않았다
  30~49   억지스럽다. 나오면 조금 어색하다
  0~29    이 대사에 어긋난다

몸짓이 `none` 이면 "몸짓 없이 말하는 영상만 튼다"는 뜻이다. 감정이 뚜렷한 대사인데
none 이면 낮게, 평범한 말이면 높게 매긴다.

숫자만 한 줄로 답한다."""


def load_cache() -> dict:
    return json.loads(CACHE.read_text()) if CACHE.exists() else {}


def judge_score(case: dict, pick: str | None, cache: dict) -> float | None:
    if pick is None:
        return 0.0  # 형식을 못 지킨 응답. 운영에서는 무작위로 떨어진다.
    key = f'{case["id"]}|{pick}'
    if key in cache:
        return cache[key]
    label = pick
    if pick != "none":
        label = next((f'{pick} — {c}' for c in [""] if False), pick)
    user = f'{case["context"]}\n\n제시된 몸짓: {label}'
    raw, _, _ = ask(client_for(JUDGE[0]), JUDGE[1], JUDGE_PROMPT, user, None)
    digits = "".join(ch for ch in raw if ch.isdigit())[:3]
    score = float(digits) if digits else 0.0
    cache[key] = score
    return score


def main() -> None:
    name = sys.argv[1] if len(sys.argv) > 1 else "baseline"
    variant = VARIANTS[name]
    cases = load_dataset()
    labels = {l["id"]: l for l in json.loads((ROOT / "labels.json").read_text())}
    client = client_for(variant.provider)

    def run_one(case: dict) -> dict:
        system = variant.rewrite(case) if variant.rewrite else case["prompt"]
        context = variant.context_rewrite(case) if variant.context_rewrite else case["context"]
        try:
            raw, secs, usage = ask(client, variant.model, system, context, variant.effort)
        except Exception as exc:
            return {"id": case["id"], "pick": None, "secs": None, "error": type(exc).__name__}
        return {
            "id": case["id"], "pick": parse_pick(raw, case["keys"]),
            "secs": secs, "raw": raw,
            "out_tokens": getattr(usage, "completion_tokens", None),
        }

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(run_one, cases))

    cache = load_cache()
    for r in results:
        case = next(c for c in cases if c["id"] == r["id"])
        r["score"] = judge_score(case, r["pick"], cache)
    CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=2))

    times = [r["secs"] for r in results if r["secs"] is not None]
    lat = summarize(times)
    scored = [r for r in results if r["score"] is not None]
    accept = sum(1 for r in scored if r["score"] >= ACCEPT) / len(scored)
    broken = sum(1 for r in results if r["pick"] is None)
    agreed = [r for r in results if labels.get(r["id"], {}).get("agree")]
    strict = sum(1 for r in agreed if r["pick"] == labels[r["id"]]["pro"]) / max(len(agreed), 1)
    avg = sum(r["score"] for r in scored) / len(scored)

    print(f'\n[{name}] {variant.model} effort={variant.effort}')
    print(f'  수용률(70점 이상)  {accept:.0%}   평균 점수 {avg:.1f}')
    print(f'  완전일치(합의 {len(agreed)}건)  {strict:.0%}')
    print(f'  지연 p50 {lat["p50"]:.2f}s  p90 {lat["p90"]:.2f}s  max {lat["max"]:.2f}s')
    print(f'  1초 미만 비율 {lat["under_1s"]:.0%}   형식 깨짐 {broken}건')

    (ROOT / f"result_{name}.json").write_text(
        json.dumps({"variant": name, "model": variant.model, "effort": variant.effort,
                    "accept": accept, "avg_score": avg, "strict": strict,
                    "latency": lat, "broken": broken, "results": results},
                   ensure_ascii=False, indent=2, default=str)
    )
    push_to_langfuse(name, variant, cases, results)


def push_to_langfuse(name, variant, cases, results) -> None:
    try:
        from langfuse import Langfuse
    except ImportError:
        return
    lf = Langfuse()
    for r in results:
        case = next(c for c in cases if c["id"] == r["id"])
        with lf.start_as_current_observation(
            name=f"clip_pick/{name}", as_type="generation", model=variant.model,
            input={"발화": case["reply"], "후보수": len(case["keys"])},
            metadata={"variant": name, "case": r["id"], "effort": variant.effort},
        ) as gen:
            gen.update(output={"pick": r.get("pick"), "raw": r.get("raw")})
            if r.get("score") is not None:
                gen.score(name="acceptability", value=r["score"])
            if r.get("secs") is not None:
                gen.score(name="latency_s", value=round(r["secs"], 3))
    lf.flush()
    print(f'  → Langfuse 전송 완료 (http://127.0.0.1:3100)')


if __name__ == "__main__":
    main()
