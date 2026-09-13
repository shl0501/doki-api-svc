"""읽기용 공개 URL 조립.

여기서 보는 것은 하나다 — **`file_store.key` 를 저장된 그대로 쓰는가.**

058 이 모든 키에 `api-svc/` 를 붙였는데, 객체를 새 접두사로 복사하기 전인 환경에서는
그 키로 만든 URL 이 403 이다. 그렇다고 DB 의 키를 고치면 시드를 다시 심을 때마다
되돌아온다(시드가 정본 키를 담고 있다). 그래서 **읽는 순간에만** 떼어 낸다.
"""

import pytest

from app.config import get_settings
from app.services import storage

CDN = "https://cdn.example.test"
KEY = "api-svc/characters/5/gallery/abc/original.mp4"


@pytest.fixture
def cdn(monkeypatch):
    monkeypatch.setattr(get_settings(), "cdn_base_url", CDN, raising=False)
    monkeypatch.setattr(get_settings(), "cdn_strip_key_prefix", "", raising=False)


def test_key_is_used_as_stored_by_default(cdn):
    """기본값은 비어 있다. 복사가 끝난 환경에서 키가 잘리면 안 된다."""
    assert storage.public_url(KEY) == f"{CDN}/{KEY}"


def test_prefix_is_stripped_when_configured(cdn, monkeypatch):
    monkeypatch.setattr(get_settings(), "cdn_strip_key_prefix", "api-svc/", raising=False)
    assert storage.public_url(KEY) == f"{CDN}/characters/5/gallery/abc/original.mp4"


def test_trailing_slash_is_optional(cdn, monkeypatch):
    """`api-svc` 로 적어도 `api-svc/` 와 같게 동작해야 한다 — 설정 실수로 갈리면 안 된다."""
    monkeypatch.setattr(get_settings(), "cdn_strip_key_prefix", "api-svc", raising=False)
    assert storage.public_url(KEY) == f"{CDN}/characters/5/gallery/abc/original.mp4"


def test_only_the_leading_prefix_goes(cdn, monkeypatch):
    """가운데에 같은 낱말이 있어도 앞의 것만 떼야 한다."""
    monkeypatch.setattr(get_settings(), "cdn_strip_key_prefix", "api-svc/", raising=False)
    key = "api-svc/characters/api-svc/x.jpg"
    assert storage.public_url(key) == f"{CDN}/characters/api-svc/x.jpg"


def test_key_without_the_prefix_is_left_alone(cdn, monkeypatch):
    """이미 옛 자리 키면 건드릴 것이 없다."""
    monkeypatch.setattr(get_settings(), "cdn_strip_key_prefix", "api-svc/", raising=False)
    key = "characters/5/gallery/abc/original.mp4"
    assert storage.public_url(key) == f"{CDN}/{key}"
