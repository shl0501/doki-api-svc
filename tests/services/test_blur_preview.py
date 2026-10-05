import io

from PIL import Image

from app.services.media.blur import blur_image, blur_key


def test_blur_key_sits_next_to_the_source():
    assert blur_key("api-svc/characters/6/shorts/abc/thumb.jpg") == "api-svc/characters/6/shorts/abc/thumb_blur.jpg"
    assert blur_key("api-svc/characters/2/gallery/def/original.png") == "api-svc/characters/2/gallery/def/thumb_blur.jpg"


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
