"""모든 미디어에 흐린 미리보기(`thumb_blur`)를 만든다 — content-media 배포 잡이 마지막에 부른다.

잠긴 사람(성인 인증 전·유료 미구매)에게는 이 사본만 준다(`app/services/media/blur.py`).
원본 썸네일이 있으면 그걸, 없는 사진은 원본 그림을 흐린다. 썸네일 없는 영상은 흐릴 그림이
없으니 건너뛴다 — 그 미디어는 잠긴 사람에게 미리보기 없이 나간다.

이미 흐린 사본이 있는 미디어는 건너뛰므로 배포마다 다시 돌려도 새 미디어만 처리한다.

실행:
  uv run python -m scripts.make_blurred_thumbs [--dry-run]
"""

from __future__ import annotations

import argparse

from sqlalchemy import create_engine, select
from sqlalchemy.engine import Connection

from app.clients import build_s3_client
from app.config import get_settings
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.services.media.blur import BLUR_VARIANT, blur_image, blur_key


def pending_sources(conn: Connection) -> dict[int, str]:
    """media_id -> 흐릴 원본 키. 흐린 사본이 이미 있는 미디어는 뺀다.

    썸네일이 있으면 썸네일이 먼저다(작고 이미 격자 비율이다). 없으면 사진의 원본.
    """
    done = set(
        conn.execute(
            select(FileStore.media_id).where(FileStore.variant_type == BLUR_VARIANT)
        ).scalars()
    )
    rows = conn.execute(
        select(FileStore.media_id, FileStore.variant_type, FileStore.key, Media.media_type)
        .join(Media, Media.id == FileStore.media_id)
        .where(FileStore.variant_type.in_(["thumb", "original"]))
    ).all()
    sources: dict[int, str] = {}
    for media_id, variant, key, media_type in rows:
        if media_id in done or not key:
            continue
        if variant == "thumb":
            sources[media_id] = key
        elif media_type == "image":
            sources.setdefault(media_id, key)
    return sources


def run(conn: Connection, *, s3_client, dry_run: bool = False) -> int:
    from app.services.storage import s3

    sources = pending_sources(conn)
    made = 0
    for media_id, source in sorted(sources.items()):
        target = blur_key(source)
        print(f"blur: media {media_id} ← {source}")
        if dry_run:
            continue
        try:
            content, width, height = blur_image(s3.get_bytes(s3_client, source))
            s3.put_bytes(s3_client, key=target, content=content, content_type="image/jpeg")
        except Exception as exc:  # 한 장이 깨져도 나머지는 만든다. 그 미디어는 미리보기 없이 나간다.
            print(f"  실패(건너뜀): {exc}")
            continue
        conn.execute(
            FileStore.__table__.insert(),
            [{
                "media_id": media_id,
                "variant_type": BLUR_VARIANT,
                "key": target,
                "size_byte": len(content),
                "width": width,
                "height": height,
            }],
        )
        made += 1
    print(f"흐린 미리보기 {made}개 생성 (대상 {len(sources)}개)")
    return made


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="쓰지 않고 대상만 출력한다")
    args = parser.parse_args(argv)
    engine = create_engine(get_settings().database_url_sync, pool_pre_ping=True)
    with engine.begin() as conn:
        # 진입점이 외부 클라이언트를 만든다(ADR-0035 X3).
        run(conn, dry_run=args.dry_run, s3_client=build_s3_client(get_settings()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
