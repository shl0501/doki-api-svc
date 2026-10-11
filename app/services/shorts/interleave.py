"""웹 숏츠 피드에서 유료 편을 무료 편 사이에 띄엄띄엄 끼운다.

## 왜

웹은 유료 숏츠("너에게만")만 돈을 받고 나머지는 무료다. 정렬(`sort_order`·최신순)을 그대로
따르면 한 캐릭터가 한꺼번에 올린 유료 편이 줄지어 나와서, 피드 첫 줄이 자물쇠 벽이 된다
(dev 2026-10-10: 58편 중 3·4·5번째가 연달아 유료). 무료 편을 3~4개 보다가 유료 편이
한 번씩 "툭" 나와야 한다.

## 규칙

- 무료 흐름과 유료 흐름을 따로 `sort_order DESC, id DESC` 로 읽는다. 각 흐름 안의 순서는
  예전 피드와 같다.
- 무료를 `gap` 개 낸 뒤 유료 하나. `gap` 은 3 또는 4 이고, 유료 몇 번째인지(`k`)와 시드로
  정한다 — 같은 시드면 몇 번을 불러도 같은 자리다.
- 시드는 회원(게스트는 0)과 한국 날짜로 만들고 **커서에 싣는다.** 스크롤 중에 자정을 넘어도
  이어지는 장은 첫 장과 같은 시드로 이어진다.
- 무료가 바닥나면 남은 유료를 끝에 이어 낸다. 유료가 바닥나면 무료만 이어진다.
- 유료 여부는 `access_tier` 로 가른다(산 편도 유료 흐름에 남는다). 해금 여부로 가르면 한
  편을 산 순간 두 흐름의 경계가 바뀌어 이어지는 장이 어긋난다.

## 커서

`{"m": 1, "s": 시드, "f": [sort_order, id] | null, "p": [...] | null, "n": 마지막 유료 뒤
낸 무료 수, "k": 지금까지 낸 유료 수}`. `f`·`p` 는 각 흐름에서 마지막으로 낸 편이다. 앱과
캐릭터 필터 목록은 이 경로를 타지 않으므로 예전 커서(`{"sort_order", "id"}`)를 그대로 쓴다.
"""

from __future__ import annotations

import zlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Generic, Protocol, TypeVar
from zoneinfo import ZoneInfo

# 웹 하루 상한(`web_free.KST`)과 같은 경계. 그 모듈은 모델을 잔뜩 끌고 와서 따로 둔다.
KST = ZoneInfo("Asia/Seoul")

MIX_CURSOR_MARK = "m"
GAP_MIN = 3
GAP_MAX = 4


class _Row(Protocol):
    id: int
    sort_order: int


R = TypeVar("R", bound=_Row)


def mix_seed(member_id: int | None, now: datetime | None = None) -> int:
    """회원·한국 날짜별 시드. 같은 사람은 하루 동안 같은 배치를 본다."""
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    day = moment.astimezone(KST).date().isoformat()
    return zlib.crc32(f"{member_id or 0}:{day}".encode())


def paid_gap(seed: int, k: int) -> int:
    """`k` 번째 유료 편 앞에 둘 무료 편 수(3 또는 4)."""
    span = GAP_MAX - GAP_MIN + 1
    return GAP_MIN + zlib.crc32(f"{seed}:{k}".encode()) % span


def is_mix_cursor(cursor: dict | None) -> bool:
    return bool(cursor) and cursor.get(MIX_CURSOR_MARK) == 1


@dataclass
class MixState:
    seed: int
    free_after: tuple[int, int] | None = None
    paid_after: tuple[int, int] | None = None
    since_paid: int = 0
    paid_count: int = 0

    @classmethod
    def start(cls, seed: int) -> "MixState":
        return cls(seed=seed)

    @classmethod
    def from_cursor(cls, cursor: dict) -> "MixState":
        def pos(value) -> tuple[int, int] | None:
            if not value:
                return None
            return int(value[0]), int(value[1])

        return cls(
            seed=int(cursor["s"]),
            free_after=pos(cursor.get("f")),
            paid_after=pos(cursor.get("p")),
            since_paid=int(cursor.get("n") or 0),
            paid_count=int(cursor.get("k") or 0),
        )

    def to_cursor(self) -> dict:
        return {
            MIX_CURSOR_MARK: 1,
            "s": self.seed,
            "f": list(self.free_after) if self.free_after else None,
            "p": list(self.paid_after) if self.paid_after else None,
            "n": self.since_paid,
            "k": self.paid_count,
        }


@dataclass
class MixPage(Generic[R]):
    rows: list[R] = field(default_factory=list)
    next_state: MixState | None = None


def interleave(free: list[R], paid: list[R], state: MixState, limit: int) -> MixPage[R]:
    """두 흐름에서 한 장(`limit` 편)을 엮는다.

    `free`·`paid` 는 `state` 의 위치 다음부터 정렬된 행이고, 각각 `limit` 편보다 많이(보통
    `limit + 1`) 받아 와야 한다 — 그래야 "이 장에서 다 썼다"와 "흐름이 끝났다"를 가른다.
    남은 행이 하나라도 있으면 다음 장이 있다.
    """
    out: list[R] = []
    fi = pi = 0
    s = MixState(
        seed=state.seed,
        free_after=state.free_after,
        paid_after=state.paid_after,
        since_paid=state.since_paid,
        paid_count=state.paid_count,
    )
    while len(out) < limit:
        has_free = fi < len(free)
        has_paid = pi < len(paid)
        if not has_free and not has_paid:
            break
        paid_turn = s.since_paid >= paid_gap(s.seed, s.paid_count)
        if has_paid and (paid_turn or not has_free):
            row = paid[pi]
            pi += 1
            s.paid_after = (int(row.sort_order or 0), row.id)
            s.paid_count += 1
            s.since_paid = 0
        else:
            row = free[fi]
            fi += 1
            s.free_after = (int(row.sort_order or 0), row.id)
            s.since_paid += 1
        out.append(row)
    more = fi < len(free) or pi < len(paid)
    return MixPage(rows=out, next_state=s if more else None)
