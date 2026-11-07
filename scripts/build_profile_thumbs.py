"""캐릭터 대표 사진의 축소본(`thumb`)을 만든다 — 배포 잡(character-media) 끝에서 돈다.

대표 사진 원본은 2MB 안팎 PNG 다. 초기 캐릭터(1~7)는 예전에 손으로 돌린 `make_thumbnails` 로
축소본이 있지만, 그 뒤 배포 잡(profile-photos·character-media)으로 대표 사진을 얹은 캐릭터
(서지안·남규리·강하린·한지우·윤서린 등)는 원본만 있어 웹 카드·목록 아바타가 원본을 받았다.

그래서 대표 사진을 얹는 잡들 뒤에서 매번 "축소본이 없는 대표 사진"만 골라 만든다. 숏츠·게시물과
같은 변형(`file_store.variant_type='thumb'`, 원본과 같은 자산 폴더의 `thumb.jpg`)이다.

- 멱등: 축소본 행이 이미 있는 미디어는 건드리지 않는다. 다시 돌리면 아무것도 하지 않는다.
- 배포를 막지 않는다: 한 장이 실패해도 나머지는 만들고, 실패는 경고만 남긴다(종료 코드 0).
  축소본이 없으면 API 가 원본으로 폴백하므로 화면은 느릴 뿐 깨지지 않는다.
- 원본은 S3 에서 읽는다(set_profile_photos 와 같은 권한). 읽기에 실패하면 CDN 주소로 받는다
  — 대표 사진은 공개 등급이라 서명 없이 열린다.

실행:
  uv run python -m scripts.build_profile_thumbs [--dry-run]
"""

from __future__ import annotations

import argparse
from urllib.request import urlopen

from sqlalchemy import Engine, create_engine, insert, select
from sqlalchemy.orm import aliased

from app.clients import build_s3_client
from app.config import get_settings
from app.models.character.character_media import CharacterMedia, ProfileUsage
from app.models.media.file_store import FileStore
from app.services.media.thumbs import THUMB, shrink_image
from app.services.storage import placement, s3


def missing(conn) -> list[tuple[int, str]]:
    """축소본이 없는 대표 사진들. [(media_id, 원본 key)] — media_id 순."""
    thumb = aliased(FileStore)
    rows = conn.execute(
        select(FileStore.media_id, FileStore.key)
        .join(CharacterMedia, CharacterMedia.media_id == FileStore.media_id)
        .outerjoin(thumb, (thumb.media_id == FileStore.media_id) & (thumb.variant_type == THUMB))
        .where(
            CharacterMedia.usage_type == ProfileUsage.PROFILE_PHOTO,
            FileStore.variant_type == "original",
            FileStore.key.is_not(None),
            thumb.id.is_(None),
        )
        .distinct()
        .order_by(FileStore.media_id)
    ).all()
    return [(media_id, key) for media_id, key in rows]


def _read_original(s3_client, key: str) -> bytes:
    try:
        return s3.get_bytes(s3_client, key)
    except Exception:  # noqa: BLE001 — 읽기 권한이 없으면 공개 CDN 으로 받는다
        with urlopen(s3.media_url(key), timeout=30) as res:  # noqa: S310 — 우리 CDN 주소다
            return res.read()


def build(engine: Engine, *, s3_client, dry_run: bool = False) -> tuple[int, int]:
    """축소본이 없는 대표 사진마다 하나씩 만든다. (만듦, 실패)."""
    with engine.connect() as conn:
        todo = missing(conn)
    print(f"축소본이 없는 대표 사진 {len(todo)}장")
    if dry_run:
        for media_id, key in todo:
            print(f"  · media {media_id} {key}")
        return 0, 0
    if todo and not s3.s3_enabled():
        print("warn: S3 설정이 없어 축소본을 만들지 않는다 — API 는 원본으로 폴백한다")
        return 0, len(todo)

    made = failed = 0
    for media_id, key in todo:
        try:
            raw = _read_original(s3_client, key)
            body, width, height = shrink_image(raw)
            # 원본과 같은 자산 폴더에 둔다(공개 원본이면 축소본도 공개). 옛 구조 키면 새 자산.
            thumb_key = placement.variant_asset(key).key(THUMB, "jpg")
            s3.put_bytes(s3_client, key=thumb_key, content=body, content_type="image/jpeg")
        except Exception as exc:  # noqa: BLE001 — 한 장이 막혀도 나머지는 만든다
            print(f"warn: media {media_id} 축소본 실패 — {type(exc).__name__}: {str(exc)[:160]}")
            failed += 1
            continue
        # 한 장마다 커밋한다. 뒤에서 실패해도 이미 올린 것의 행은 남아 다음 배포가 다시 안 만든다.
        with engine.begin() as conn:
            conn.execute(
                insert(FileStore).values(
                    media_id=media_id, variant_type=THUMB, key=thumb_key,
                    size_byte=len(body), width=width, height=height,
                )
            )
        made += 1
        print(f"  ✓ media {media_id}  {len(raw) // 1024}KB → {len(body) // 1024}KB ({width}x{height})")
    print(f"축소본 만듦 {made} · 실패 {failed}")
    return made, failed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="만들지 않고 대상만 출력한다")
    args = parser.parse_args(argv)
    engine = create_engine(get_settings().database_url_sync, pool_pre_ping=True)
    # 진입점이 외부 클라이언트를 만든다(ADR-0035 X3).
    build(engine, dry_run=args.dry_run, s3_client=build_s3_client(get_settings()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
