"""갤러리 사진의 그리드용 축소본을 만든다.

프로필 게시물 격자는 칸 하나가 화면 1/3 폭인데, 축소본이 없는 장은 원본을 그대로
내려받는다. 한 화면에 열두 칸이 깔리므로 2MB 짜리 열두 장이 한꺼번에 나가고, 그동안
격자는 빈칸으로 남는다. 폭 512 로 줄여 두면 같은 화면이 한 장 값도 안 되는 양으로 뜬다.

이미 축소본이 있는 장은 건드리지 않는다. 다시 돌려도 새로 만든 것만 올라간다.

    uv run python -m scripts.build_gallery_thumbs [--dry-run]
"""

from __future__ import annotations

import argparse
import asyncio
import io
import subprocess
import sys
from urllib.request import urlopen

from PIL import Image
from sqlalchemy import text

from app.clients import build_s3_client
from app.config import get_settings
from app.db.session import AsyncSessionLocal
from app.services.storage import placement, s3

#: 격자 칸의 실제 폭(3열, 400pt 화면)은 130pt 남짓이다. 3배 화면을 감안해도 512 면 넉넉하다.
WIDTH = 512
QUALITY = 82

SQL = text(
    """
    select distinct gm.media_id, o.key
    from gallery_media gm
    join file_store o on o.media_id = gm.media_id and o.variant_type = 'original'
    left join file_store t on t.media_id = gm.media_id and t.variant_type = 'thumb'
    where t.id is null
    order by gm.media_id
    """
)


VIDEO_SUFFIXES = (".mp4", ".mov", ".m4v", ".webm")


def _video_frame(url: str) -> bytes:
    """영상에서 대표 프레임 한 장.

    맨 앞이 아니라 0.5초 지점을 쓴다. 첫 프레임은 페이드인 중이라 새까만 경우가 많다.
    ffmpeg 이 필요한 만큼만 범위로 받아 오므로 7MB 를 통째로 내려받지 않는다.
    """
    out = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", "0.5", "-i", url, "-frames:v", "1", "-f", "image2", "-"],
        capture_output=True,
        timeout=120,
    )
    if out.returncode != 0 or not out.stdout:
        raise RuntimeError(out.stderr.decode()[:160] or "프레임을 못 뽑았다")
    return out.stdout


def _shrink(raw: bytes) -> tuple[bytes, int, int]:
    im = Image.open(io.BytesIO(raw))
    # EXIF 회전을 미리 굽는다. 축소본은 메타를 버리므로 안 구우면 눕는다.
    im = im.convert("RGB")
    if im.width > WIDTH:
        height = round(im.height * WIDTH / im.width)
        im = im.resize((WIDTH, height), Image.LANCZOS)
    out = io.BytesIO()
    im.save(out, format="JPEG", quality=QUALITY, optimize=True)
    return out.getvalue(), im.width, im.height


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    # 진입점이 외부 클라이언트를 만든다(ADR-0035 X3).
    s3_client = build_s3_client(get_settings())

    if not s3.s3_enabled():
        print("S3 설정이 없어 올릴 수 없다.", file=sys.stderr)
        return 1

    made = skipped = failed = 0
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(SQL)).all()
        print(f"축소본이 없는 사진 {len(rows)}장")
        for media_id, key in rows:
            if args.dry_run:
                print(f"  · media {media_id} {key}")
                continue
            url = s3.media_url(key)
            try:
                if key.lower().endswith(VIDEO_SUFFIXES):
                    raw = _video_frame(url)
                else:
                    with urlopen(url, timeout=30) as res:
                        raw = res.read()
                body, w, h = _shrink(raw)
            except Exception as exc:  # noqa: BLE001 - 한 장이 막혀도 나머지는 만든다
                print(f"  ✗ media {media_id}: {exc}")
                failed += 1
                continue

            try:
                # 원본과 같은 자산 폴더에 둔다. 지우거나 옮길 때 한 덩어리로 다뤄진다.
                # 원본이 아직 옛 구조의 키면 보호 등급의 새 자산에 둔다.
                thumb_key = placement.variant_asset(key).key("thumb", "jpg")
                s3.put_bytes(s3_client, key=thumb_key, content=body, content_type="image/jpeg")
            except Exception as exc:  # noqa: BLE001
                print(f"  ✗ media {media_id} 업로드: {exc}")
                failed += 1
                continue

            await db.execute(
                text(
                    "insert into file_store (media_id, variant_type, key, size_byte, width, height)"
                    " values (:m, 'thumb', :k, :s, :w, :h)"
                ),
                {"m": media_id, "k": thumb_key, "s": len(body), "w": w, "h": h},
            )
            await db.commit()
            made += 1
            print(f"  ✓ media {media_id}  {len(raw) // 1024}KB → {len(body) // 1024}KB")

    print(f"\n만듦 {made} · 건너뜀 {skipped} · 실패 {failed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
