"""적재 도구가 원천 파일을 새 자리에 놓는 절차(ADR-0032).

키는 무작위라(`keys.new_asset`) "이 원천을 이미 올렸나"를 키로 알 수 없다. 판별은
`file_store.source_ref` 가 한다. 적재 도구는 모두 같은 순서로 움직인다.

1. 원천의 이름(`source_ref`)을 계산한다. 옛 구조에서 키로 쓰던 문자열 그대로다 — 옛 행은
   마이그레이션 131 이 `source_ref = key` 로 채웠으므로, 같은 문자열이어야 이미 적재된 것을
   다시 올리지 않는다.
2. `find(source_ref)` 로 행을 찾는다. 있으면 올리지도 넣지도 않는다. 그 행의 `key` 가 옛 구조든
   새 구조든 상관없다 — 옮기는 일은 이전 잡(`scripts.relocate_media`)이 한다.
3. 없으면 `upload_asset` 으로 새 자산에 올리고, 돌려받은 값으로 `file_store` 행을 넣는다.

올린 뒤 행을 넣기 전에 죽으면 객체만 남고, 다음 실행은 새 키로 다시 올린다. 남은 객체는
어느 행도 가리키지 않아 주소가 나갈 길이 없다 — 받아들인다. 대신 올리기 전에 할 수 있는 검증
(파일 유무·크기)은 부르는 쪽이 먼저 끝낸다.

DB 실행은 부르는 쪽 몫이다. `find` 는 문장만 만들어서 동기 Connection 과 AsyncSession 양쪽에서 쓴다.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from sqlalchemy import Select, select

from app.models.media.file_store import FileStore
from app.services.storage import keys, s3


@dataclass(frozen=True)
class SourceFile:
    """올릴 파일 하나. `body` 가 경로면 실제로 올릴 때만 읽는다."""

    variant: str
    ext: str
    source_ref: str
    content_type: str
    body: Path | bytes

    @property
    def size(self) -> int:
        return len(self.body) if isinstance(self.body, bytes) else self.body.stat().st_size

    def read(self) -> bytes:
        return self.body if isinstance(self.body, bytes) else self.body.read_bytes()


def find(source_ref: str) -> Select:
    """이 원천으로 등록된 행의 (media_id, key). 없으면 결과가 비어 있다."""
    return (
        select(FileStore.media_id, FileStore.key)
        .where(FileStore.source_ref == source_ref)
        .order_by(FileStore.id)
        .limit(1)
    )


def scoped_ref(source_ref: str, kind: str) -> str:
    """공개 종류로 올리는 사본의 원천 이름. 보호 종류는 원천 이름 그대로다.

    같은 원본을 대표 사진(공개)으로도 단계 사진(보호)으로도 쓸 수 있다. 미디어 하나는 자산
    폴더 하나이고 폴더 하나는 등급 하나라, 둘은 서로 다른 미디어여야 한다. 원천 이름이 같으면
    나중에 온 쪽이 먼저 온 쪽의 미디어를 찾아 등급이 섞인다 — 그래서 공개 쪽 이름에 종류를 붙인다.
    """
    if keys.access_class(kind) == keys.PUBLIC:
        return f"{source_ref}#{kind}"
    return source_ref


def upload_asset(
    character_id: int,
    kind: str,
    files: Sequence[SourceFile],
    *,
    s3_client,
    dry_run: bool = False,
) -> list[dict]:
    """파일들을 새 자산 하나(한 폴더)에 올린다. 돌려주는 값은 `file_store` 에 넣을 열이다.

    원본과 그 축소본처럼 한 미디어를 이루는 파일은 한 번에 넘긴다 — 그래야 같은 폴더에 모인다.
    """
    asset = keys.new_asset(character_id, kind)
    rows = []
    for file in files:
        key = asset.key(file.variant, file.ext)
        print(f"upload: {file.source_ref} -> {key} ({file.size // 1024}KB)")
        if not dry_run:
            s3.put_bytes(s3_client, key=key, content=file.read(), content_type=file.content_type)
        rows.append(
            {
                "variant_type": file.variant,
                "key": key,
                "source_ref": file.source_ref,
                "size_byte": file.size,
            }
        )
    return rows


def variant_asset(source_key: str) -> keys.Asset:
    """이미 있는 파일에서 만든 변형(축소본 등)이 놓일 자산.

    원본이 새 구조면 같은 폴더다. 아직 옛 구조면 원본 옆에 둘 수 없으니(옛 구조에는 더 쓰지
    않는다) 보호 등급의 새 자산을 뽑는다 — 원본이 어느 등급으로 옮겨질지 여기서는 모른다.
    """
    asset = keys.asset_of(source_key)
    if asset is not None:
        return asset
    character_id = keys.character_id_of(source_key)
    if character_id is None:
        raise ValueError(f"캐릭터 자산의 키가 아닙니다: {source_key}")
    return keys.new_asset(character_id, "media_variant")
