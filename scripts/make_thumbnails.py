"""이미지 자산의 썸네일(JPEG) 변형을 만들어 S3 에 올리고 file_store 에 등록한다.

지금 모든 이미지가 평균 2.2MB PNG 다. 40pt 아바타 하나를 그리려고 2.8MB 를 받고,
갤러리 그리드 한 화면이면 35MB 가 나간다. 캐시를 아무리 키워도 첫 로딩은 그대로다.

PNG → JPEG 변환만으로 7~8배, 512px 로 줄이면 20~30배가 준다. 표시 크기(아바타 40pt,
그리드 셀 130pt)의 2배 이상이라 육안으로는 원본과 구분되지 않는다.

원본은 건드리지 않는다. 같은 자산 폴더에 variant 를 하나 더 두고, 큰 화면(프로필 헤더,
게시글 상세)은 계속 원본을 쓴다. 원본이 아직 옛 구조의 키면 옆에 두지 않고 보호 등급의 새
자산에 둔다(`placement.variant_asset`). "이미 만들었나"는 그 미디어의 variant 행으로 본다.

실행:
  uv run python -m scripts.make_thumbnails            # 미리보기(만들지 않음)
  uv run python -m scripts.make_thumbnails --apply

주의: S3 읽기 권한(GetObject)이 없어도 된다. 원본은 공개 CDN 에서 받는다.
"""

from __future__ import annotations

import argparse
import asyncio
import subprocess
import tempfile
from pathlib import Path

from sqlalchemy import select

from app.clients import build_s3_client
from app.config import get_settings
from app.db.session import AsyncSessionLocal
from app.models.media.file_store import FileStore
from app.models.gallery.gallery_media import GalleryMedia
from app.models.media.media import Media
from app.models.shorts.shorts import Shorts
from app.services.storage import keys, placement, s3

# 썸네일 변형 이름. 원본(original)·역재생본(reverse)과 같은 축이다.
THUMB = "thumb"
# 가장 큰 소비처는 게시글 그리드 셀(약 130pt)이다. 3배 화면이면 390px 이라
# 512px 이면 여유가 있고, 아바타(40pt)에는 넘치도록 충분하다.
THUMB_WIDTH = 512
# 전체화면 상세용. 3배 화면 폭(약 1200px)을 덮는다. 해상도는 원본과 같지만
# PNG → JPEG 변환만으로 7~8배가 준다.
LARGE = "large"
LARGE_WIDTH = 1280
JPEG_QUALITY = 3  # ffmpeg -q:v (2~5 권장, 낮을수록 고화질)


def build_still(src: str, dst: Path, *, is_video: bool, width: int) -> bool:
    """정지 이미지를 만든다. 영상이면 앞부분에서 한 프레임을 뽑는다.

    영상은 URL 을 그대로 넘긴다 — ffmpeg 이 HTTP range 로 필요한 앞부분만 읽으므로
    수십 MB 를 통째로 받지 않는다.
    """
    args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    if is_video:
        # 0초는 검은 프레임인 경우가 있어 조금 뒤를 집는다.
        args += ["-ss", "1"]
    args += [
        "-i", src,
        "-frames:v", "1",
        "-vf", f"scale='min({width},iw)':-2",
        "-q:v", str(JPEG_QUALITY),
        str(dst),
    ]
    result = subprocess.run(args, capture_output=True)
    return result.returncode == 0 and dst.exists() and dst.stat().st_size > 0


async def main(apply: bool) -> None:
    # 진입점이 외부 클라이언트를 만든다(ADR-0035 X3).
    s3_client = build_s3_client(get_settings())
    async with AsyncSessionLocal() as db:
        rows = list(
            await db.execute(
                select(FileStore, Media)
                .join(Media, Media.id == FileStore.media_id)
                .where(FileStore.variant_type == "original")
                .order_by(FileStore.id)
            )
        )
        existing = {
            (media_id, variant)
            for media_id, variant in await db.execute(
                select(FileStore.media_id, FileStore.variant_type).where(
                    FileStore.variant_type.in_([THUMB, LARGE])
                )
            )
        }
        # 영상 정지컷은 게시글·쇼츠에 쓰이는 것만 — 통화 클립까지 하면 5GB 를 받는다.
        poster_media = set(await db.scalars(select(GalleryMedia.media_id))) | set(
            await db.scalars(select(Shorts.media_id))
        )

    # 만들 것: (파일, 미디어, variant, 폭)
    jobs: list[tuple] = []
    for fs, media in rows:
        is_video = media.media_type == "video"
        if is_video and fs.media_id not in poster_media:
            continue
        for variant, width in ((THUMB, THUMB_WIDTH), (LARGE, LARGE_WIDTH)):
            # 영상은 목록용 정지컷 하나면 된다. 상세에서는 영상 자체를 튼다.
            if is_video and variant == LARGE:
                continue
            if (fs.media_id, variant) in existing:
                continue
            jobs.append((fs, media, variant, width))

    print(f"원본 {len(rows)}개 · 만들 변형 {len(jobs)}개")
    if not apply:
        print("미리보기 모드다. 실제로 만들려면 --apply 를 붙인다.")
        return

    made = skipped = 0
    total_before = total_after = 0
    cache: dict[str, Path] = {}
    # 한 원본의 변형들(thumb·large)은 한 자산에 모은다.
    assets: dict[str, keys.Asset] = {}

    with tempfile.TemporaryDirectory() as tmp:
        tmpdir = Path(tmp)
        for index, (fs, media, variant, width) in enumerate(jobs, 1):
            is_video = media.media_type == "video"
            dst = tmpdir / f"{variant}.jpg"
            dst.unlink(missing_ok=True)
            try:
                if is_video:
                    # ffmpeg 이 HTTP range 로 앞부분만 읽는다(통째로 안 받는다).
                    source = s3.media_url(fs.key)
                else:
                    # 같은 원본으로 변형을 둘 만드니 한 번만 내려받아 재사용한다.
                    src = cache.get(fs.key)
                    if src is None:
                        src = tmpdir / f"src_{fs.id}"
                        src.write_bytes(s3.get_bytes(s3_client, fs.key))
                        cache[fs.key] = src
                    source = str(src)
                if not build_still(source, dst, is_video=is_video, width=width):
                    skipped += 1
                    continue
                content = dst.read_bytes()
                if fs.key not in assets:
                    assets[fs.key] = placement.variant_asset(fs.key)
                key = assets[fs.key].key(variant, "jpg")
                s3.put_bytes(s3_client, key=key, content=content, content_type="image/jpeg")
            except Exception as exc:  # noqa: BLE001 — 한 장 실패가 전체를 멈추면 안 된다
                print(f"  실패 {fs.key[:52]} [{variant}] — {type(exc).__name__}")
                skipped += 1
                continue

            total_before += fs.size_byte or 0
            total_after += len(content)

            async with AsyncSessionLocal() as db:
                db.add(
                    FileStore(
                        media_id=fs.media_id,
                        variant_type=variant,
                        key=key,
                        size_byte=len(content),
                    )
                )
                await db.commit()
            made += 1
            if index % 20 == 0 or index == len(jobs):
                print(f"  {index}/{len(jobs)}")

    print(f"\n생성 {made}개 · 건너뜀 {skipped}개")
    if made:
        print(f"변형 합계 {total_after / 1048576:.1f}MB")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="실제로 만들어 올린다")
    asyncio.run(main(parser.parse_args().apply))
