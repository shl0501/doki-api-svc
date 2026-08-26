"""후보 구성. 한 번에 하나만 바꿔야 무엇이 효과였는지 알 수 있다.

프롬프트 손질은 전부 '출력을 줄이는' 방향이다. 실측에서 지연의 대부분이 출력
토큰 생성이었기 때문이다(판단문 한 문장 + 순위 3줄 = 50~60토큰).
"""

import re

from core import Variant


def _drop_judgment(case: dict) -> str:
    """판단문을 빼고 1위만 받는다. 로그의 근거는 잃지만 출력이 1/4 로 준다."""
    p = case["prompt"]
    p = p.replace("판단: <방금 말의 감정과 상황을 한 문장으로>\n", "")
    p = re.sub(r"2위: <key> <점수>\n3위: <key> <점수>\n", "", p)
    p = p.replace(
        "각 후보를 **따로따로** 그 기준에 대 보고 점수를 매겨라. 순위를 먼저 정하고",
        "가장 맞는 하나만 골라 `1위: <key> <점수>` 한 줄로 답한다. 설명하지 마라.\n(",
    )
    return p


def _keys_only(case: dict) -> str:
    """후보 설명(제목·이럴 때·묘사)을 걷고 key 만 남긴다. 입력을 줄이는 쪽."""
    p = case["prompt"]
    head, _, tail = p.partition("후보:\n")
    lines = [l for l in tail.splitlines() if l.strip()]
    keys = [l.strip().split()[0].lstrip("-").strip() for l in lines]
    return head + "후보:\n" + ", ".join(k for k in keys if k)


def _both(case: dict) -> str:
    return _keys_only({"prompt": _drop_judgment(case)})


def _last_pair(case: dict) -> str:
    """마지막 유저 한 마디 + 캐릭터가 방금 한 말."""
    lines = case["context"].splitlines()
    last = lines[-1]  # "캐릭터가 방금 한 말: ..."
    prior = [l for l in lines[:-1] if l.startswith("유저: ")]
    return "\n".join(([prior[-1]] if prior else []) + [last])


def _reply_only(case: dict) -> str:
    """캐릭터가 방금 한 말만."""
    return case["context"].splitlines()[-1]


VARIANTS = {
    # 지금 운영 구성
    "baseline": Variant("baseline", "gemini", "gemini-3.1-flash-lite", "none"),
    # 같은 프롬프트, 모델만 위로
    "flash35": Variant("flash35", "gemini", "gemini-3.5-flash", "none"),
    "flash37": Variant("flash37", "gemini", "gemini-3.7-flash", "none"),
    "nano": Variant("nano", "openai", "gpt-4.1-nano"),
    "gpt5nano": Variant("gpt5nano", "openai", "gpt-5-nano", "minimal"),
    # 프롬프트를 줄인 것
    "lite_nojudge": Variant("lite_nojudge", "gemini", "gemini-3.1-flash-lite", "none", _drop_judgment),
    "flash35_nojudge": Variant("flash35_nojudge", "gemini", "gemini-3.5-flash", "none", _drop_judgment),
    "flash35_keysonly": Variant("flash35_keysonly", "gemini", "gemini-3.5-flash", "none", _keys_only),
    "flash35_both": Variant("flash35_both", "gemini", "gemini-3.5-flash", "none", _both),
    # 맥락을 얼마나 보여 줄 것인가 — 모델·프롬프트는 운영 그대로 두고 이것만 바꾼다.
    # 판단문은 뺀 상태에서 비교한다 — 출력이 지연의 대부분이라, 그걸 남겨 두면
    # 맥락 차이가 출력 시간에 묻힌다.
    "ctx_full": Variant("ctx_full", "gemini", "gemini-3.1-flash-lite", "none", _drop_judgment),
    "ctx_lastpair": Variant("ctx_lastpair", "gemini", "gemini-3.1-flash-lite", "none",
                            _drop_judgment, context_rewrite=_last_pair),
    "ctx_replyonly": Variant("ctx_replyonly", "gemini", "gemini-3.1-flash-lite", "none",
                             _drop_judgment, context_rewrite=_reply_only),
}


def _slim(keep: str):
    """후보 한 줄에서 남길 것만 남긴다.

    운영 형식은 `- key | 제목 | 무드 | 묘사 | 이럴 때: 용도` 다. 묘사와 '이럴 때' 는
    거의 같은 말을 두 번 하는 자리라(예: "무례한 말에 화를 낸다" / "무례한 말에 화가
    났을 때") 둘 중 하나를 걷어도 뜻이 남는지가 이 실험의 물음이다.
    """

    def rewrite(case: dict) -> str:
        head, _, tail = case["prompt"].partition("후보:\n")
        out = []
        for line in tail.splitlines():
            if not line.strip().startswith("-"):
                continue
            parts = [p.strip() for p in line.lstrip("- ").split("|")]
            key = parts[0]
            title = parts[1] if len(parts) > 1 else ""
            mood = next((p for p in parts if p in ("밝음", "어두움")), "")
            when = next((p for p in parts if p.startswith("이럴 때:")), "")
            desc = next((p for p in parts[2:]
                         if p not in ("밝음", "어두움") and not p.startswith("이럴 때:")), "")
            picked = {
                "usewhen": [key, title, mood, when],
                "desconly": [key, title, mood, desc],
                "keytitle": [key, title, mood],
                "keyonly": [key],
            }[keep]
            out.append("- " + " | ".join(p for p in picked if p))
        return head + "후보:\n" + "\n".join(out)

    return rewrite


def _compose(*fns):
    """앞엣것의 결과를 뒤엣것에 넘긴다."""
    def rewrite(case: dict) -> str:
        prompt = case["prompt"]
        for fn in fns:
            prompt = fn({**case, "prompt": prompt})
        return prompt
    return rewrite


# 맥락은 ②(마지막 한 쌍) 고정, 판단문 제거 고정. 후보 설명만 깎아 가며 본다.
for _name, _keep in (("usewhen", "usewhen"), ("desconly", "desconly"),
                     ("keytitle", "keytitle"), ("keyonly", "keyonly")):
    VARIANTS[f"slim_{_name}"] = Variant(
        f"slim_{_name}", "gemini", "gemini-3.1-flash-lite", "none",
        _compose(_drop_judgment, _slim(_keep)), context_rewrite=_last_pair,
    )


def _drop_judgment_only(case: dict) -> str:
    """판단문만 뺀다. 2·3위는 남긴다 — 반복 회피가 그 순위를 먹고 산다."""
    return case["prompt"].replace("판단: <방금 말의 감정과 상황을 한 문장으로>\n", "")


# 판단문만 뺀 것 (나머지는 운영 그대로) — 2·3위 제거 효과와 섞이지 않게 따로 본다.
VARIANTS["nojudge_only"] = Variant(
    "nojudge_only", "gemini", "gemini-3.1-flash-lite", "none", _drop_judgment_only)

# 지금까지 쓴 것 전부: 판단문·2·3위 제거 + 후보 설명 제거 + 맥락 마지막 한 쌍
VARIANTS["all_in"] = Variant(
    "all_in", "gemini", "gemini-3.1-flash-lite", "none",
    _compose(_drop_judgment, _slim("keyonly")), context_rewrite=_last_pair)


# TTFT 가 지연의 91% 라, 제공자를 바꾸면 그 부분이 통째로 달라진다.
# 운영 프롬프트·맥락 그대로 두고 모델만 갈아 본다(판단문은 이미 뺀 구성).
VARIANTS["oai_41nano"] = Variant(
    "oai_41nano", "openai", "gpt-4.1-nano", None, _drop_judgment_only)
VARIANTS["oai_5nano"] = Variant(
    "oai_5nano", "openai", "gpt-5-nano", "minimal", _drop_judgment_only)
VARIANTS["oai_41mini"] = Variant(
    "oai_41mini", "openai", "gpt-4.1-mini", None, _drop_judgment_only)
