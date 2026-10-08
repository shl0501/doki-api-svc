"""객체 키를 만드는 곳 — 캐릭터 자산의 키는 여기서만 나온다(ADR-0032).

    api-svc/{public|protected}/characters/{characterId}/{assetId}/{variant}.{ext}

- 접근 등급이 맨 앞이다. CDN 은 `api-svc/public/` 만 서명 없이 열고 나머지는 서명을 요구한다.
- 등급은 자산의 **종류**(kind)로 정한다. 지금 유료인지 무료인지가 아니다 — 무료 항목은 모두에게
  서명해 주면 되므로, 운영자가 유료로 바꿔도 객체는 움직이지 않는다.
- 공개 종류는 아래 표에 적힌 것뿐이다. 표에 없는 종류는 protected 다 — 새 종류가 생겼을 때
  잊어도 원본이 새는 쪽으로는 실수가 나지 않는다.
- assetId 는 무작위다. 내용 해시도 아니고 clip_key·photo_key 같은 이름도 아니다. 폴더 이름에서
  읽을 수 있는 것이 없어야, 응답에 실린 다른 값으로 위치를 맞힐 수 없다.
- 한 폴더(자산)에는 한 등급만 있다. 등급이 assetId 위에 있어서 섞을 수가 없다. 잠긴 항목의
  흐린 사본은 원본과 무관한 자기 자산(`blur_preview`)으로 public 에 둔다.
- 용도(쇼츠·갤러리·통화 …)는 경로에 없다. 같은 자산이 여러 곳에 쓰이고, 그건 DB 가 안다.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

SERVICE_PREFIX = "api-svc"

PUBLIC = "public"
PROTECTED = "protected"

#: 누구에게나 언제든 보여도 되는 종류. 여기 없는 종류는 전부 protected 다.
PUBLIC_KINDS = frozenset(
    {
        "profile_photo",  # 캐릭터 프로필 사진
        "story_card",  # 만남 전 이야기 카드
        "blur_preview",  # 잠긴 항목의 흐린 사본
    }
)

_CANONICAL = re.compile(
    rf"^{SERVICE_PREFIX}/(?P<access>{PUBLIC}|{PROTECTED})/characters/(?P<character_id>\d+)/"
    r"(?P<asset_id>[0-9a-f]{32})/(?P<file>[A-Za-z0-9_.-]+)$"
)
_VARIANT = re.compile(r"^[a-z0-9_]+$")
_EXT = re.compile(r"^[a-z0-9]+$")
# 옛 구조(ADR-0007)와 새 구조 어느 쪽 키에서든 캐릭터를 읽는다 — 흐린 사본을 만들 때만 쓴다.
_CHARACTER = re.compile(r"(?:^|/)characters/(\d+)/")


def access_class(kind: str) -> str:
    return PUBLIC if kind in PUBLIC_KINDS else PROTECTED


@dataclass(frozen=True)
class Asset:
    """자산 하나 = 폴더 하나. 원본·화질별 사본·축소본이 이 안에 모인다."""

    access: str
    character_id: int
    asset_id: str

    @property
    def prefix(self) -> str:
        return f"{SERVICE_PREFIX}/{self.access}/characters/{self.character_id}/{self.asset_id}/"

    def key(self, variant: str, ext: str) -> str:
        ext = ext.lstrip(".").lower()
        if not _VARIANT.match(variant) or not _EXT.match(ext):
            raise ValueError(f"invalid variant or extension: {variant!r}.{ext!r}")
        return f"{self.prefix}{variant}.{ext}"


def new_asset(character_id: int, kind: str) -> Asset:
    """새 자산 자리. 같은 내용을 다시 올려도 새 자리다 — 키는 불변이고 교체는 포인터로 한다."""
    return Asset(access_class(kind), int(character_id), uuid.uuid4().hex)


def asset_of(key: str) -> Asset | None:
    """새 구조 키가 속한 자산. 같은 자산에 변형(축소본 등)을 더할 때 쓴다. 옛 구조 키면 None."""
    m = _CANONICAL.match(key)
    if m is None:
        return None
    return Asset(m["access"], int(m["character_id"]), m["asset_id"])


def is_canonical(key: str) -> bool:
    return _CANONICAL.match(key) is not None


def character_id_of(key: str) -> int | None:
    m = _CHARACTER.search(key)
    return int(m.group(1)) if m else None
