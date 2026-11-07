"""옛 구조의 미디어 객체를 접근 등급 구조로 옮긴다 — 배포 잡(ADR-0032).

    api-svc/characters/{cid}/{category}/{assetId}/{file}
        ->  api-svc/{public|protected}/characters/{cid}/{무작위 assetId}/{file}

옮기는 것은 `file_store` 가 가리키는 객체다. 미디어 하나의 변형들(원본·화질별·축소본)은 새
자산 하나에 함께 간다. 예외 둘:

- 흐린 사본(`thumb_blur`)은 원본과 무관한 자기 공개 자산으로 간다. 원본 옆에 있던 것이
  2026-10-08 제보의 원인이다.
- 립싱크 매니페스트는 세그먼트 폴더째 자기 자산으로 간다(세그먼트는 DB 에 낱개로 없다).

등급은 그 미디어가 **어디에 쓰이는가**로 정한다. 프로필 사진으로만 쓰이는 미디어는 public,
나머지는 전부 protected 다. 프로필 사진이 다른 쓰임(단계 사진 등)과 미디어를 나눠 쓰고 있으면
프로필용을 새 미디어·공개 자산으로 떼어 낸다 — 미디어 하나는 등급 하나다.

**복사만 한다. 옛 객체는 지우지 않는다.** 그래서 이 잡이 도는 동안에도, 끝난 뒤에도 옛 주소는
그대로 열린다(이미 그 주소를 들고 있는 클라이언트가 깨지지 않는다). 옛 자리를 닫는 것은 CDN
쪽 일이다(infra v3/009).

`media_relocation` 표에 옛 키 -> 새 키를 **복사 전에** 적는다. 복사와 DB 교체 사이에 죽어도
다음 실행이 같은 새 키로 이어 간다(새 키는 무작위라 적어 두지 않으면 매번 달라진다). 몇 번을
돌려도 결과가 같고, 옮길 것이 없으면 아무것도 하지 않는다.

한 번에 다 옮기지 않아도 된다. 배포는 잡이 끝나기를 10분만 기다리므로(`aws ecs wait
tasks-stopped`), 정해진 시간(`--max-seconds`, 기본 6분)을 쓰면 남은 것을 두고 정상 종료한다.
옛 자리와 새 자리가 섞여 있는 동안에도 응답은 멀쩡하다 — 어느 쪽 키든 주소가 만들어진다.

실행:
  uv run python -m scripts.relocate_media [--dry-run] [--limit N] [--max-seconds S]
"""

from __future__ import annotations

import argparse
import posixpath
import time
from collections import defaultdict
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

import app.models  # noqa: F401 - 메타데이터에 모든 표를 올린다(미디어를 참조하는 표를 찾는다)
from app.clients import build_s3_client
from app.config import get_settings
from app.db.base import Base
from app.models.character.character_media import CharacterMedia, ProfileUsage
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.services.media.blur import BLUR_VARIANT
from app.services.storage import keys, placement

LIPSYNC_MANIFEST = "lipsync_manifest"
OLD_PREFIX = f"{keys.SERVICE_PREFIX}/characters/"

relocation = sa.table(
    "media_relocation",
    sa.column("old_key", sa.String),
    sa.column("new_key", sa.String),
    sa.column("state", sa.String),
    sa.column("updated_at", sa.DateTime),
)

PLANNED, COPIED, SWITCHED = "planned", "copied", "switched"


@dataclass(frozen=True)
class Row:
    id: int
    media_id: int
    variant: str | None
    key: str


def _old_rows(conn: Connection) -> dict[int, list[Row]]:
    """옛 구조 키를 가진 file_store 행을 미디어별로."""
    rows = conn.execute(
        sa.select(FileStore.id, FileStore.media_id, FileStore.variant_type, FileStore.key)
        .where(FileStore.key.like(f"{OLD_PREFIX}%"))
        .order_by(FileStore.media_id, FileStore.id)
    ).all()
    by_media: dict[int, list[Row]] = defaultdict(list)
    for id_, media_id, variant, key in rows:
        by_media[media_id].append(Row(id_, media_id, variant, key))
    return by_media


def _media_references() -> list[sa.Column]:
    """media.id 를 가리키는 컬럼들 — 파일 표와 태그는 '쓰임'이 아니라 뺀다."""
    out = []
    for table in Base.metadata.tables.values():
        if table.name in ("file_store", "media_tag"):
            continue
        for fk in table.foreign_keys:
            if fk.column.table.name == "media":
                out.append(fk.parent)
    return out


def _profile_usage(conn: Connection) -> tuple[set[int], set[int]]:
    """(프로필 사진으로만 쓰이는 미디어, 프로필 사진이면서 다른 데도 쓰이는 미디어)."""
    profile = set(
        conn.execute(
            sa.select(CharacterMedia.media_id).where(
                CharacterMedia.usage_type == ProfileUsage.PROFILE_PHOTO
            )
        ).scalars()
    )
    if not profile:
        return set(), set()
    shared: set[int] = set()
    for column in _media_references():
        stmt = sa.select(column).where(column.in_(profile))
        if column.table.name == CharacterMedia.__tablename__:
            stmt = stmt.where(CharacterMedia.usage_type != ProfileUsage.PROFILE_PHOTO)
        shared.update(conn.execute(stmt).scalars())
    return profile - shared, shared


def _target(conn: Connection, old_key: str, make_new_key) -> tuple[str, str]:
    """옛 키의 새 자리와 진행 상태. 처음 보는 키면 새 자리를 정해 적어 둔다."""
    found = conn.execute(
        sa.select(relocation.c.new_key, relocation.c.state).where(relocation.c.old_key == old_key)
    ).first()
    if found is not None:
        return found.new_key, found.state
    new_key = make_new_key()
    conn.execute(sa.insert(relocation).values(old_key=old_key, new_key=new_key, state=PLANNED))
    return new_key, PLANNED


def _mark(conn: Connection, old_key: str, state: str) -> None:
    conn.execute(
        sa.update(relocation)
        .where(relocation.c.old_key == old_key)
        .values(state=state, updated_at=sa.func.now())
    )


def _copy(engine: Engine, old_key: str, make_new_key, *, copy_objects) -> str:
    """객체 하나를 새 자리에 둔다. 새 키를 돌려준다. 이미 복사했으면 다시 하지 않는다."""
    with engine.begin() as conn:
        new_key, state = _target(conn, old_key, make_new_key)
    if state == PLANNED:
        copy_objects(old_key, new_key)
        with engine.begin() as conn:
            _mark(conn, old_key, COPIED)
    return new_key


def _copy_lipsync_folder(s3_client, old_key: str, new_key: str) -> None:
    """매니페스트가 있는 폴더를 통째로 옮긴다. 폴더 안 상대 경로는 그대로 둔다."""
    from app.services.storage import s3

    old_dir = posixpath.dirname(old_key) + "/"
    new_dir = posixpath.dirname(new_key) + "/"
    for key in s3.list_keys(s3_client, old_dir):
        s3.copy(s3_client, key, new_dir + key[len(old_dir):])


def _copy_one(s3_client, old_key: str, new_key: str) -> None:
    from app.services.storage import s3

    s3.copy(s3_client, old_key, new_key)


def _switch(conn: Connection, row: Row, new_key: str, *, public: bool) -> None:
    """DB 가 새 자리를 가리키게 한다. 옛 키는 source_ref 에 남는다(적재 도구의 판별 값).

    공개로 가는 프로필 사진은 판별 값에 종류를 붙인다(`placement.scoped_ref`). 같은 원천 파일이
    단계 사진으로도 올라올 수 있고 그건 protected 여야 하므로, 둘이 같은 값으로 서로를 찾으면 안 된다.
    """
    ref = conn.execute(
        sa.select(sa.func.coalesce(FileStore.source_ref, FileStore.key)).where(FileStore.id == row.id)
    ).scalar_one()
    if public and row.variant != BLUR_VARIANT:
        ref = placement.scoped_ref(ref, "profile_photo")
    conn.execute(sa.update(FileStore).where(FileStore.id == row.id).values(key=new_key, source_ref=ref))
    _mark(conn, row.key, SWITCHED)


def relocate_media(engine: Engine, rows: list[Row], *, public: bool, s3_client) -> int:
    """미디어 하나의 행들을 옮긴다. 옮긴 행 수를 돌려준다."""
    character_id = keys.character_id_of(rows[0].key)
    if character_id is None:
        print(f"  건너뜀(캐릭터를 읽을 수 없음): {rows[0].key}")
        return 0
    main = keys.new_asset(character_id, "profile_photo" if public else "media")
    moves: list[tuple[Row, str]] = []
    for row in rows:
        name = posixpath.basename(row.key)
        if row.variant == BLUR_VARIANT:
            new_key = _copy(
                engine,
                row.key,
                lambda: keys.new_asset(character_id, "blur_preview").key("blur", "jpg"),
                copy_objects=lambda o, n: _copy_one(s3_client, o, n),
            )
        elif row.variant == LIPSYNC_MANIFEST:
            new_key = _copy(
                engine,
                row.key,
                lambda name=name: keys.new_asset(character_id, LIPSYNC_MANIFEST).prefix + name,
                copy_objects=lambda o, n: _copy_lipsync_folder(s3_client, o, n),
            )
        else:
            # 이 미디어의 다른 변형이 이미 자리를 받았으면 그 자산을 따라간다(이어 하기).
            new_key = _copy(
                engine, row.key, lambda name=name: main.prefix + name,
                copy_objects=lambda o, n: _copy_one(s3_client, o, n),
            )
            placed = keys.asset_of(new_key)
            if placed is not None:
                main = placed
        moves.append((row, new_key))
    # 변형들을 한 번에 바꾼다 — 원본은 새 자리, 축소본은 옛 자리인 상태가 응답에 보이지 않게.
    with engine.begin() as conn:
        for row, new_key in moves:
            _switch(conn, row, new_key, public=public)
    return len(moves)


def split_profile_photo(engine: Engine, media_id: int, *, s3_client) -> bool:
    """다른 데도 쓰이는 미디어에서 프로필 사진용을 새 미디어·공개 자산으로 떼어 낸다.

    원래 미디어는 건드리지 않는다(protected 로 따로 옮겨진다). 프로필 연결만 새 미디어로 옮긴다.
    """
    with engine.begin() as conn:
        source = conn.execute(
            sa.select(FileStore).where(
                FileStore.media_id == media_id,
                FileStore.variant_type.isnot(None),
                FileStore.variant_type.notin_([BLUR_VARIANT, LIPSYNC_MANIFEST]),
            )
        ).all()
        media_type, status = conn.execute(
            sa.select(Media.media_type, Media.status).where(Media.id == media_id)
        ).one()
    if not source:
        return False
    character_id = keys.character_id_of(source[0].key)
    if character_id is None:
        return False
    asset = keys.new_asset(character_id, "profile_photo")
    copies = []
    for fs in source:
        name = posixpath.basename(fs.key)
        ref = placement.scoped_ref(fs.source_ref or fs.key, "profile_photo")
        new_key = _copy(engine, ref, lambda name=name: asset.prefix + name, copy_objects=lambda _o, n, k=fs.key: _copy_one(s3_client, k, n))
        placed = keys.asset_of(new_key)
        if placed is not None:
            asset = placed
        copies.append((fs, ref, new_key))
    with engine.begin() as conn:
        new_media_id = conn.execute(
            sa.insert(Media).values(media_type=media_type, status=status).returning(Media.id)
        ).scalar_one()
        conn.execute(
            sa.insert(FileStore),
            [
                {
                    "media_id": new_media_id,
                    "variant_type": fs.variant_type,
                    "key": new_key,
                    "source_ref": ref,
                    "size_byte": fs.size_byte,
                    "width": fs.width,
                    "height": fs.height,
                    "length": fs.length,
                    "description": fs.description,
                }
                for fs, ref, new_key in copies
            ],
        )
        conn.execute(
            sa.update(CharacterMedia)
            .where(
                CharacterMedia.media_id == media_id,
                CharacterMedia.usage_type == ProfileUsage.PROFILE_PHOTO,
            )
            .values(media_id=new_media_id)
        )
        for _, ref, _ in copies:
            _mark(conn, ref, SWITCHED)
    return True


def run(
    engine: Engine,
    *,
    s3_client,
    dry_run: bool = False,
    limit: int | None = None,
    max_seconds: float | None = None,
    clock=time.monotonic,
) -> dict[str, int]:
    started = clock()
    if not dry_run:
        # 시드가 넣은 행은 판별 값이 비어 있다(번들에 그 컬럼이 없다). 옛 구조의 키가 곧 원천 이름이다.
        with engine.begin() as conn:
            conn.execute(
                sa.update(FileStore)
                .where(FileStore.source_ref.is_(None), FileStore.key.like(f"{OLD_PREFIX}%"))
                .values(source_ref=FileStore.key)
            )
    with engine.connect() as conn:
        by_media = _old_rows(conn)
        profile_only, shared = _profile_usage(conn)

    stats = {"media": 0, "files": 0, "split": 0, "failed": 0, "left": 0}
    todo = sorted(by_media.items())
    if limit is not None:
        todo = todo[:limit]
    print(f"relocate: 옮길 미디어 {len(by_media)}개 (이번 실행 {len(todo)}개), 프로필 분리 대상 {len(shared)}개")
    if dry_run:
        for media_id, rows in todo:
            access = keys.PUBLIC if media_id in profile_only else keys.PROTECTED
            for row in rows:
                print(f"  media {media_id} [{access}] {row.variant}: {row.key}")
        for media_id in sorted(shared):
            print(f"  media {media_id}: 프로필 사진용을 새 미디어로 분리")
        return stats

    # 분리가 먼저다 — 분리 뒤에는 원래 미디어가 프로필 쓰임을 잃어 protected 로 판정된다.
    for media_id in sorted(shared):
        try:
            if split_profile_photo(engine, media_id, s3_client=s3_client):
                stats["split"] += 1
        except Exception as exc:  # 한 건이 막혀도 나머지는 옮긴다. 다음 실행이 이어 한다.
            print(f"  실패(분리, media {media_id}): {exc}")
            stats["failed"] += 1

    for done, (media_id, rows) in enumerate(todo):
        if max_seconds is not None and clock() - started >= max_seconds:
            stats["left"] = len(todo) - done
            break
        try:
            stats["files"] += relocate_media(
                engine, rows, public=media_id in profile_only, s3_client=s3_client
            )
            stats["media"] += 1
        except Exception as exc:
            print(f"  실패(media {media_id}): {exc}")
            stats["failed"] += 1
    print(
        f"relocate: 미디어 {stats['media']}개·파일 {stats['files']}개 이동, "
        f"프로필 분리 {stats['split']}개, 실패 {stats['failed']}개, 남음 {stats['left']}개"
    )
    return stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="쓰지 않고 무엇을 옮길지 출력만 한다")
    parser.add_argument("--limit", type=int, default=None, help="이번 실행에서 옮길 미디어 수 상한")
    parser.add_argument("--max-seconds", type=float, default=360.0, help="이 시간을 쓰면 남은 것을 두고 끝낸다")
    args = parser.parse_args(argv)
    engine = sa.create_engine(get_settings().database_url_sync, pool_pre_ping=True)
    # 진입점이 외부 클라이언트를 만든다(ADR-0035 X3).
    stats = run(
        engine, s3_client=build_s3_client(get_settings()), dry_run=args.dry_run,
        limit=args.limit, max_seconds=args.max_seconds,
    )
    # 실패가 있으면 잡을 실패로 끝낸다 — 배포가 "다 옮겼다"고 착각하지 않게. 다시 돌리면 이어 한다.
    return 1 if stats["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
