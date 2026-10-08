"""객체 키 규약(ADR-0032) — 접근 등급이 맨 앞, 폴더 이름은 무작위, 공개는 적힌 종류뿐."""

import pytest

from app.services.storage import keys


def test_unknown_kinds_default_to_protected():
    """새 종류를 표에 넣는 것을 잊으면 '안 보인다'로 드러나야지 원본이 새면 안 된다."""
    for kind in ("shorts", "gallery", "call_clip", "chat_photo", "stage_photo", "something_new", ""):
        assert keys.access_class(kind) == keys.PROTECTED, kind


def test_only_the_listed_kinds_are_public():
    assert keys.PUBLIC_KINDS == {"profile_photo", "story_card", "blur_preview"}
    for kind in keys.PUBLIC_KINDS:
        assert keys.new_asset(1, kind).prefix.startswith("api-svc/public/characters/1/")


def test_key_shape():
    asset = keys.new_asset(6, "shorts")
    key = asset.key("original", ".MP4")
    assert key == f"api-svc/protected/characters/6/{asset.asset_id}/original.mp4"
    assert keys.is_canonical(key)
    assert keys.asset_of(key) == asset


def test_asset_ids_are_random_and_carry_no_meaning():
    a, b = keys.new_asset(6, "shorts"), keys.new_asset(6, "shorts")
    assert a.asset_id != b.asset_id
    assert len(a.asset_id) == 32 and int(a.asset_id, 16) >= 0


def test_blur_preview_never_shares_a_folder_with_its_source():
    """흐린 사본 주소에서 원본 주소를 유도할 수 없어야 한다(2026-10-08 제보)."""
    source = keys.new_asset(6, "shorts")
    preview = keys.new_asset(6, "blur_preview")
    assert preview.access == keys.PUBLIC and source.access == keys.PROTECTED
    assert preview.asset_id != source.asset_id


@pytest.mark.parametrize(
    "key",
    [
        "api-svc/characters/6/shorts/6965733974cf36f80775158a2efaf7e5/thumb.jpg",  # 옛 구조
        "api-svc/protected/characters/6/night_wind_down__selfie/original.png",  # 읽히는 폴더 이름
        "api-svc/protected/characters/6/shorts/6965733974cf36f80775158a2efaf7e5/thumb.jpg",  # 용도
        "api-svc/private/characters/6/6965733974cf36f80775158a2efaf7e5/thumb.jpg",  # 없는 등급
        "characters/6/6965733974cf36f80775158a2efaf7e5/thumb.jpg",
    ],
)
def test_non_canonical_keys_are_recognised(key):
    assert not keys.is_canonical(key)
    assert keys.asset_of(key) is None


@pytest.mark.parametrize("variant,ext", [("../x", "jpg"), ("thumb", "jp/g"), ("Thumb Blur", "jpg"), ("a", "")])
def test_variant_and_extension_cannot_escape_the_folder(variant, ext):
    with pytest.raises(ValueError):
        keys.new_asset(1, "shorts").key(variant, ext)


def test_character_is_readable_from_either_layout():
    assert keys.character_id_of("api-svc/characters/6/shorts/abc/thumb.jpg") == 6
    assert keys.character_id_of(keys.new_asset(7, "shorts").key("thumb", "jpg")) == 7
    assert keys.character_id_of("api-svc/tts/voice/abc.mp3") is None
