"""잠긴 콘텐츠의 미리보기 — 흐린 썸네일.

성인 인증 전이거나 아직 사지 않은 유료 콘텐츠도 목록에는 뜬다(무엇이 있는지는 보여야
가입·구매할 이유가 생긴다). 그런데 예전에는 미리보기로 **원본 썸네일**을 그대로 줬고, 흐림은
화면에서만 걸었다. 주소를 아는 사람은 인증·구매 없이 원본을 볼 수 있었다.

그래서 서버가 흐린 사본(`thumb_blur`)을 따로 두고, 잠긴 사람에게는 그것만 준다. 흐린 사본이
아직 없으면 **아무것도 주지 않는다** — 원본으로 떨어지면 다시 같은 구멍이 열린다.
"""

from __future__ import annotations

import io

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.media.file_store import FileStore
from app.services.storage import keys
from app.services.storage import s3 as storage

BLUR_VARIANT = "thumb_blur"

#: 흐린 사본의 폭. 격자 셀을 채울 만큼이면 된다 — 어차피 형체만 남는다.
_BLUR_WIDTH = 360
#: 이 폭까지 줄였다가 다시 키운다. 작을수록 형체가 뭉개진다.
_SAMPLE_WIDTH = 18


def blur_key(source_key: str) -> str:
    """흐린 사본이 놓일 새 자리 — 원본과 무관한 공개 자산이다(ADR-0032).

    원본 옆에 두면 흐린 사본의 주소에서 원본 주소가 나온다(2026-10-08 제보: `thumb_blur.jpg` 를
    `thumb.jpg` 로 바꾸면 원본이 열렸다). 그래서 폴더 이름부터 새로 뽑는다 — 둘의 연결은
    `file_store` 행(같은 media_id)에만 있다. 부를 때마다 다른 키가 나온다.
    """
    character_id = keys.character_id_of(source_key)
    if character_id is None:
        raise ValueError(f"캐릭터 자산의 키가 아닙니다: {source_key}")
    return keys.new_asset(character_id, "blur_preview").key("blur", "jpg")


def blur_image(content: bytes) -> tuple[bytes, int, int]:
    """그림을 알아볼 수 없을 만큼 흐린 JPEG 로 만든다. (바이트, 가로, 세로)."""
    from PIL import Image, ImageFilter

    with Image.open(io.BytesIO(content)) as img:
        img = img.convert("RGB")
        w, h = img.size
        height = max(1, round(h * _BLUR_WIDTH / w))
        small = img.resize(
            (_SAMPLE_WIDTH, max(1, round(h * _SAMPLE_WIDTH / w))), Image.Resampling.BILINEAR
        )
        out = small.resize((_BLUR_WIDTH, height), Image.Resampling.BILINEAR)
        out = out.filter(ImageFilter.GaussianBlur(radius=12))
        buf = io.BytesIO()
        out.save(buf, format="JPEG", quality=70, optimize=True)
        return buf.getvalue(), _BLUR_WIDTH, height


async def blurred_thumb_urls(db: AsyncSession, media_ids: list[int]) -> dict[int, str]:
    """media_id -> 흐린 미리보기 URL. 흐린 사본이 없는 미디어는 키가 빠진다."""
    if not media_ids:
        return {}
    rows = await db.execute(
        select(FileStore.media_id, FileStore.key).where(
            FileStore.media_id.in_(media_ids), FileStore.variant_type == BLUR_VARIANT
        )
    )
    return {media_id: storage.media_url(key) for media_id, key in rows.all() if key}
