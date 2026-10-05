"""쇼츠·게시물(갤러리) 콘텐츠를 DB에 적재한다 — 배포 잡(content-media)용.

시드 번들은 스냅샷이라 손으로 행을 더하면 dev-media-review 변환의 번호 매김을
밀어 버린다(가드 테스트가 잡는다). 그래서 새 콘텐츠는 여기서 DB에 직접 넣는다:

- **id 는 시퀀스가 채번한다** — 명시 id 가 없으니 충돌도, 번호 밀림도 없다.
- **멱등성은 원본 파일 key 로 판정한다** — file_store 에 그 key 가 있으면 전부 건너뛴다.
- 번들에 포함한 원본·썸네일을 DB 행보다 먼저 S3 에 올린다. 내용 해시 키라 같은
  배포를 다시 실행해도 기존 객체는 건너뛴다.

실행:
  uv run python -m scripts.load_content_media [--dry-run]
"""

from __future__ import annotations

import argparse
from pathlib import Path

from sqlalchemy import create_engine, select

from app.config import get_settings
from app.models.gallery.gallery import Gallery
from app.models.gallery.gallery_media import GalleryMedia
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.models.credit.product import Product, ProductShorts
from app.models.shorts.shorts import Shorts

#: 등록할 콘텐츠. **한 미디어를 쇼츠와 게시물 양쪽에 함께 건다** — 쇼츠에 뜨는 것과
#: 갤러리에 뜨는 것은 같은 콘텐츠다(2026-10-04 운영 규칙). 한쪽에만 올리는 항목은 `main` 이
#: 거절한다. 19금은 `"audience_rating": "ADULT"` 를 적는다(안 적으면 ALL). 등급도 양쪽이 같다.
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
        "thumb_size_byte": 41033,
        "shorts": True,
        "gallery": True,
    },
    {
        # 지안 — 공원 돌담에 앉아 쉬는 영상. 2026-10-05 사용자 지정: 19금, 무료.
        "character_id": 8,
        "media_type": "video",
        "original_key": "api-svc/characters/8/gallery/aba56baafdb062950e9acf693218dd79/original.mp4",
        "thumb_key": "api-svc/characters/8/shorts/aba56baafdb062950e9acf693218dd79/thumb.jpg",
        "size_byte": 4641838,
        "width": 704,
        "height": 1280,
        "thumb_size_byte": 110755,
        "shorts": True,
        "gallery": True,
        "audience_rating": "ADULT",
    },
    {
        # 소민 — 거울 셀카. 2026-10-05 사용자 지정: 19금, 무료.
        "character_id": 6,
        "media_type": "video",
        "original_key": "api-svc/characters/6/gallery/7e005bb6cb3190c1026b694cca192c50/original.mp4",
        "thumb_key": "api-svc/characters/6/shorts/7e005bb6cb3190c1026b694cca192c50/thumb.jpg",
        "size_byte": 3900743,
        "width": 816,
        "height": 1104,
        "thumb_size_byte": 50243,
        "shorts": True,
        "gallery": True,
        "audience_rating": "ADULT",
    },
    {
        # 소민 — 의자에 앉은 니트 가디건. 2026-10-05 사용자 지정: 19금, 유료 10크레딧.
        "character_id": 6,
        "media_type": "video",
        "original_key": "api-svc/characters/6/gallery/7f7ea5959588745166d7fdf79ec89f6a/original.mp4",
        "thumb_key": "api-svc/characters/6/shorts/7f7ea5959588745166d7fdf79ec89f6a/thumb.jpg",
        "size_byte": 4750070,
        "width": 816,
        "height": 1104,
        "thumb_size_byte": 70058,
        "shorts": True,
        "gallery": True,
        "audience_rating": "ADULT",
        "credit_price": 10,
    },
    {
        # 소민 — 소파 위 민소매. 2026-10-05 사용자 지정: 19금, 유료 10크레딧.
        "character_id": 6,
        "media_type": "video",
        "original_key": "api-svc/characters/6/gallery/6965733974cf36f80775158a2efaf7e5/original.mp4",
        "thumb_key": "api-svc/characters/6/shorts/6965733974cf36f80775158a2efaf7e5/thumb.jpg",
        "size_byte": 3248586,
        "width": 816,
        "height": 1104,
        "thumb_size_byte": 49527,
        "shorts": True,
        "gallery": True,
        "audience_rating": "ADULT",
        "credit_price": 10,
    },
    {
        # 소민 — 밤의 소파. 2026-10-05 사용자 지정: 19금, 유료 10크레딧.
        "character_id": 6,
        "media_type": "video",
        "original_key": "api-svc/characters/6/gallery/ea66189801089644080bbe80db05b503/original.mp4",
        "thumb_key": "api-svc/characters/6/shorts/ea66189801089644080bbe80db05b503/thumb.jpg",
        "size_byte": 6004726,
        "width": 848,
        "height": 1072,
        "thumb_size_byte": 76891,
        "shorts": True,
        "gallery": True,
        "audience_rating": "ADULT",
        "credit_price": 10,
    },
    {
        # 소민 — 침대 위 아침. 2026-10-05 사용자 지정: 19금, 무료.
        "character_id": 6,
        "media_type": "video",
        "original_key": "api-svc/characters/6/gallery/088dc59106b014355cf89ddfaa03f404/original.mp4",
        "thumb_key": "api-svc/characters/6/shorts/088dc59106b014355cf89ddfaa03f404/thumb.jpg",
        "size_byte": 3616177,
        "width": 848,
        "height": 1072,
        "thumb_size_byte": 79103,
        "shorts": True,
        "gallery": True,
        "audience_rating": "ADULT",
    },
    {
        # 지안. 2026-10-05 사용자 지정: 일반, 무료.
        "character_id": 8,
        "media_type": "video",
        "original_key": "api-svc/characters/8/gallery/c6d53b95efa0734f4d04a4d14b5c685d/original.mp4",
        "thumb_key": "api-svc/characters/8/shorts/c6d53b95efa0734f4d04a4d14b5c685d/thumb.jpg",
        "size_byte": 11287342,
        "width": 720,
        "height": 1264,
        "thumb_size_byte": 107351,
        "shorts": True,
        "gallery": True,
    },
]


def _asset_paths(entry: dict) -> tuple[Path, Path]:
    digest = entry["original_key"].split("/")[-2]
    directory = (
        Path(__file__).resolve().parents[1] / "data" / "content_media_uploads" / digest
    )
    return directory / "original.mp4", directory / "thumb.jpg"


def _upload_assets(entry: dict, *, dry_run: bool) -> None:
    """번들 자산을 S3에 먼저 올린다. 파일 누락·크기 불일치는 DB 삽입 전에 막는다."""
    from app.services.storage import s3

    original_path, thumb_path = _asset_paths(entry)
    assets = (
        (
            original_path,
            entry["original_key"],
            entry["size_byte"],
            "video/mp4",
        ),
        (
            thumb_path,
            entry["thumb_key"],
            entry["thumb_size_byte"],
            "image/jpeg",
        ),
    )
    for path, key, expected_size, content_type in assets:
        if not path.is_file():
            raise RuntimeError(f"content media asset missing: {path}")
        actual_size = path.stat().st_size
        if actual_size != expected_size:
            raise RuntimeError(
                f"content media asset size mismatch: {path} "
                f"(expected {expected_size}, got {actual_size})"
            )
        if s3.exists(key):
            print(f"skip upload(이미 있음): {key}")
            continue
        print(f"upload: {key} ({actual_size // 1024}KB)")
        if not dry_run:
            s3.put_bytes(key=key, content=path.read_bytes(), content_type=content_type)


def _digest(entry: dict) -> str:
    """원본 키의 내용 해시 조각. 상품 코드에 쓴다 — 환경마다 같은 값이다."""
    return entry["original_key"].rstrip("/").split("/")[-2]


def _require_both_placements(entry: dict) -> None:
    """쇼츠와 게시물은 같은 콘텐츠다. 한쪽에만 올리면 두 화면이 다시 어긋난다."""
    if not (entry.get("shorts") and entry.get("gallery")):
        raise RuntimeError(
            "content media must be placed on both shorts and gallery: "
            f"{entry.get('original_key')}"
        )
    price = entry.get("credit_price")
    if price is not None and (not isinstance(price, int) or price <= 0):
        raise RuntimeError(f"credit_price must be a positive integer: {entry.get('original_key')}")
    if entry.get("audience_rating", "ALL") not in ("ALL", "ADULT"):
        raise RuntimeError(f"unknown audience_rating: {entry.get('audience_rating')!r}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="쓰지 않고 무엇을 할지 출력만 한다")
    args = parser.parse_args(argv)

    for entry in ENTRIES:
        _require_both_placements(entry)
    for entry in ENTRIES:
        _upload_assets(entry, dry_run=args.dry_run)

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
                f"register: character {entry['character_id']} · {entry.get('caption')!r}"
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
                        "size_byte": entry["thumb_size_byte"],
                        # executemany compiles one statement shape from the
                        # first row, so optional columns must also be present
                        # in every subsequent parameter group.
                        "width": None,
                        "height": None,
                    },
                ],
            )
            if entry["shorts"]:
                price = entry.get("credit_price")
                shorts_id = conn.execute(
                    Shorts.__table__.insert().returning(Shorts.__table__.c.id),
                    [
                        {
                            "character_id": entry["character_id"],
                            "media_id": media_id,
                            "caption": entry.get("caption"),
                            "audience_rating": entry.get("audience_rating", "ALL"),
                            "access_tier": "paid" if price else "free",
                            "unlock_cost": price,
                        }
                    ],
                ).scalar_one()
                if price:
                    # 유료 숏츠는 1편짜리 상품으로 판다. 같은 미디어의 게시물은 짝 숏츠가 유료라서
                    # 프로필의 "너에게만" 탭으로 가고(여자친구 단계), 사야 원본이 열린다.
                    product_id = conn.execute(
                        Product.__table__.insert().returning(Product.__table__.c.id),
                        [{
                            "code": f"shorts-{_digest(entry)}",
                            "product_type": "shorts",
                            "name": f"쇼츠 #{_digest(entry)[:8]} (캐릭터 {entry['character_id']})",
                            "credit_price": price,
                            "price_version": 1,
                            "is_active": True,
                        }],
                    ).scalar_one()
                    conn.execute(
                        ProductShorts.__table__.insert(),
                        [{"product_id": product_id, "shorts_id": shorts_id, "is_primary_offer": True}],
                    )
            if entry["gallery"]:
                gallery_id = conn.execute(
                    Gallery.__table__.insert().returning(Gallery.__table__.c.id),
                    [
                        {
                            "character_id": entry["character_id"],
                            "caption": entry.get("caption"),
                            "audience_rating": entry.get("audience_rating", "ALL"),
                        }
                    ],
                ).scalar_one()
                conn.execute(
                    GalleryMedia.__table__.insert(),
                    [{"gallery_id": gallery_id, "media_id": media_id, "content_order": 0}],
                )
    # 잠긴 사람에게 줄 흐린 미리보기. 새로 넣은 것뿐 아니라 시드로 들어온 기존 미디어도
    # 여기서 한 번에 채운다 — 이미 만든 것은 건너뛴다. 실패해도 콘텐츠 적재는 되돌리지 않는다.
    from scripts.make_blurred_thumbs import run as make_blurred_thumbs

    with engine.begin() as conn:
        make_blurred_thumbs(conn, dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
