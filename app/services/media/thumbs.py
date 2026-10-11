"""목록·카드용 축소본(`thumb` 변형).

대표 사진 원본은 2MB 안팎 PNG 다. 웹 첫 화면 카드 열두 장이 원본을 받으면 20MB 넘게 나가고
그동안 카드는 빈칸이다. 숏츠·게시물 그리드가 쓰는 것과 같은 축소본 변형(`file_store` 의
`variant_type='thumb'`, 원본과 같은 자산 폴더의 `thumb.jpg`)을 대표 사진에도 둔다 — 새 체계를
만들지 않는다. 큰 화면(프로필 헤더·통화 포스터)은 계속 원본을 쓴다.

축소본이 아직 없는 미디어는 키가 빠진다. 부르는 쪽이 원본으로 폴백한다.
"""

from __future__ import annotations

import io

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.media.file_store import FileStore
from app.services.storage import s3 as storage

#: 축소본 변형 이름. 원본(original)·흐린 사본(thumb_blur)과 같은 축이다.
THUMB = "thumb"
#: 짧은 변 기준 최대 길이. 웹 카드(약 180~240px 폭)·아바타(40pt)를 2~3배 화면에서 덮는다.
#: 세로 사진이면 폭 512 가 되어 게시물 그리드 축소본(scripts.build_gallery_thumbs)과 같다.
THUMB_SHORT_SIDE = 512
JPEG_QUALITY = 82


def shrink_image(content: bytes) -> tuple[bytes, int, int]:
    """그림을 짧은 변 512px 이하의 JPEG 로 줄인다. (바이트, 가로, 세로).

    원본이 이미 작으면 키우지 않는다(형식만 JPEG 로 바꾼다). EXIF 회전은 미리 굽는다 —
    축소본은 메타를 버리므로 안 구우면 눕는다. 투명 픽셀은 흰 바탕에 얹는다(JPEG 에는 알파가
    없어 그냥 버리면 검게 뜬다).
    """
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(content)) as src:
        img = ImageOps.exif_transpose(src)
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            img = Image.new("RGB", rgba.size, (255, 255, 255))
            img.paste(rgba, mask=rgba.getchannel("A"))
        else:
            img = img.convert("RGB")
        w, h = img.size
        short = min(w, h)
        if short > THUMB_SHORT_SIDE:
            scale = THUMB_SHORT_SIDE / short
            img = img.resize(
                (max(1, round(w * scale)), max(1, round(h * scale))), Image.Resampling.LANCZOS
            )
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=JPEG_QUALITY, optimize=True, progressive=True)
        return buf.getvalue(), img.width, img.height


async def thumb_urls(db: AsyncSession, media_ids: list[int]) -> dict[int, str]:
    """media_id -> 축소본 URL. 축소본이 없는 미디어는 키가 빠진다."""
    if not media_ids:
        return {}
    rows = await db.execute(
        select(FileStore.media_id, FileStore.key).where(
            FileStore.media_id.in_(set(media_ids)), FileStore.variant_type == THUMB
        )
    )
    return {media_id: storage.media_url(key) for media_id, key in rows.all() if key}
