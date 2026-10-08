import io

from PIL import Image

from app.services.media.blur import blur_image, blur_key


def test_blur_key_is_a_public_asset_unrelated_to_the_source():
    """흐린 사본의 주소에서 원본 주소가 나오면 안 된다(2026-10-08 제보)."""
    for source in (
        "api-svc/characters/6/shorts/6965733974cf36f80775158a2efaf7e5/thumb.jpg",
        "api-svc/protected/characters/6/0123456789abcdef0123456789abcdef/thumb.jpg",
    ):
        folder = source.split("/")[-2]
        key = blur_key(source)
        assert key.startswith("api-svc/public/characters/6/")
        assert key.endswith("/blur.jpg")
        assert folder not in key
        # 같은 원본에 다시 불러도 새 자리다 — 원본에서 계산되는 값이 아니다.
        assert blur_key(source) != key


def test_blur_destroys_detail_but_keeps_the_aspect():
    # 한 칸씩 흑백이 바뀌는 바둑판 — 디테일이 남으면 이웃 픽셀 차이가 크게 남는다.
    src = Image.new("RGB", (400, 720))
    px = src.load()
    for x in range(400):
        for y in range(720):
            px[x, y] = (255, 255, 255) if (x // 4 + y // 4) % 2 else (0, 0, 0)
    buf = io.BytesIO()
    src.save(buf, format="PNG")

    content, w, h = blur_image(buf.getvalue())
    out = Image.open(io.BytesIO(content)).convert("L")
    assert (w, h) == out.size == (360, 648)
    lo, hi = out.getextrema()
    assert hi - lo < 40, "흐림 뒤에도 원본의 무늬가 남았다"
