"""상위 모델이 고른 것을 정답으로 삼는다.

한 모델만 쓰면 그 모델의 버릇이 곧 정답이 된다. 둘을 돌려 **둘이 같은 것을 고른
케이스만 엄격 정답**으로 쓰고, 갈린 케이스는 '둘 중 아무거나 맞음'으로 느슨하게
센다 — 사람이 봐도 갈릴 자리라는 뜻이라 빠른 모델을 벌줄 근거가 못 된다.
"""

import json
import pathlib
from concurrent.futures import ThreadPoolExecutor

from core import ROOT, ask, client_for, load_dataset, parse_pick

GOLD = [
    ("gemini", "gemini-3.1-pro-preview", None, "pro"),
    ("openai", "gpt-5.1", None, "gpt51"),
]


def label_one(case: dict) -> dict:
    out = {"id": case["id"]}
    for provider, model, effort, tag in GOLD:
        try:
            raw, secs, _ = ask(client_for(provider), model, case["prompt"], case["context"], effort)
            out[tag] = parse_pick(raw, case["keys"])
            out[tag + "_secs"] = round(secs, 2)
        except Exception as exc:  # 정답 수집은 실패해도 나머지가 남는다
            out[tag] = None
            out[tag + "_error"] = type(exc).__name__
    out["agree"] = out.get("pro") is not None and out.get("pro") == out.get("gpt51")
    return out


def main() -> None:
    cases = load_dataset()
    with ThreadPoolExecutor(max_workers=6) as pool:
        labels = list(pool.map(label_one, cases))
    pathlib.Path(ROOT / "labels.json").write_text(
        json.dumps(labels, ensure_ascii=False, indent=2)
    )
    agreed = sum(1 for l in labels if l["agree"])
    print(f"{len(labels)}건 중 두 상위 모델이 합의 {agreed}건 ({agreed / len(labels):.0%})")
    for l in labels:
        mark = "=" if l["agree"] else " "
        print(f'  {mark} {l["id"]:<14} pro={str(l.get("pro")):<20} gpt5.1={l.get("gpt51")}')


if __name__ == "__main__":
    main()
