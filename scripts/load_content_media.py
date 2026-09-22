"""쇼츠·게시물(갤러리) 콘텐츠를 DB에 적재한다 — 배포 잡(content-media)용.

시드 번들은 스냅샷이라 손으로 행을 더하면 dev-media-review 변환의 번호 매김을
밀어 버린다(가드 테스트가 잡는다). 그래서 새 콘텐츠는 여기서 DB에 직접 넣는다:

- **id 는 시퀀스가 채번한다** — 명시 id 가 없으니 충돌도, 번호 밀림도 없다.
- **멱등성은 원본 파일 key 로 판정한다** — file_store 에 그 key 가 있으면 전부 건너뛴다.
- S3 업로드는 여기서 하지 않는다 — 자산은 배포 전에 CDN 에 올라가 있어야 한다
  (내용 해시 키라 안전). 이 스크립트는 메타데이터(행)만 만든다.

실행:
  uv run python -m scripts.load_content_media [--dry-run]
"""

from __future__ import annotations

import argparse

from sqlalchemy import create_engine, select

from app.config import get_settings
from app.models.gallery.gallery import Gallery
from app.models.gallery.gallery_media import GalleryMedia
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.models.shorts.shorts import Shorts

#: 등록할 콘텐츠. 한 미디어를 쇼츠·게시물 양쪽에 연결할 수 있다(자산 1 : 배치 N).
ENTRIES = [
    {
        # 지안 — 꽃길 산책 영상. 3단계 서사(계획에 없던 골목·꽃길)와 같은 결.
        "character_id": 8,
        "caption": "계획에 없던 산책",
        "media_type": "video",
        "original_key": "api-svc/characters/8/gallery/95f8a27b6da4e6e7d196a094603910fc/original.mp4",
        "thumb_key": "api-svc/characters/8/shorts/95f8a27b6da4e6e7d196a094603910fc/thumb.jpg",
        "size_byte": 5839667,
        "width": 400,
        "height": 736,
        "shorts": True,
        "gallery": True,
    },
]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="쓰지 않고 무엇을 할지 출력만 한다")
    args = parser.parse_args(argv)

    engine = create_engine(get_settings().database_url_sync, pool_pre_ping=True)
    with engine.begin() as conn:
        for entry in ENTRIES:
            existing = conn.execute(
                select(FileStore.id).where(FileStore.key == entry["original_key"])
            ).scalar_one_or_none()
            if existing is not None:
                print(f"skip(이미 등록됨): {entry['original_key']}")
                continue
            print(
                f"register: character {entry['character_id']} · {entry['caption']!r}"
                f" (shorts={entry['shorts']}, gallery={entry['gallery']})"
            )
            if args.dry_run:
                continue

            media_id = conn.execute(
                Media.__table__.insert().returning(Media.__table__.c.id),
                [{"media_type": entry["media_type"], "status": "ready"}],
            ).scalar_one()
            conn.execute(
                FileStore.__table__.insert(),
                [
                    {
                        "media_id": media_id,
                        "variant_type": "original",
                        "key": entry["original_key"],
                        "size_byte": entry["size_byte"],
                        "width": entry["width"],
                        "height": entry["height"],
                    },
                    {
                        "media_id": media_id,
                        "variant_type": "thumb",
                        "key": entry["thumb_key"],
                    },
                ],
            )
            if entry["shorts"]:
                conn.execute(
                    Shorts.__table__.insert(),
                    [
                        {
                            "character_id": entry["character_id"],
                            "media_id": media_id,
                            "caption": entry["caption"],
                        }
                    ],
                )
            if entry["gallery"]:
                gallery_id = conn.execute(
                    Gallery.__table__.insert().returning(Gallery.__table__.c.id),
                    [{"character_id": entry["character_id"], "caption": entry["caption"]}],
                ).scalar_one()
                conn.execute(
                    GalleryMedia.__table__.insert(),
                    [{"gallery_id": gallery_id, "media_id": media_id, "content_order": 0}],
                )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
