"""미디어 주소 서명.

여기서 지키는 것:
- `api-svc/public/` 밖의 주소는 전부 서명된다(기본이 서명 — 새 종류의 자산이 공개로 새지 않는다).
- 서명은 CloudFront 가 검증하는 그 문장(canned policy)에 대한 것이고 공개 키로 검증된다.
- 같은 구간에서는 같은 객체에 같은 주소가 나온다(전체 URL 을 키로 쓰는 클라이언트 캐시).
"""

import base64
import json
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa

from app.config import Settings, get_settings
from app.services import storage
from app.services.storage import signing

CDN = "https://cdn.example.test"
KEY_ID = "K2TESTKEYID"
PROTECTED = "api-svc/protected/characters/5/0123456789abcdef0123456789abcdef/original.mp4"
PUBLIC = "api-svc/public/characters/5/fedcba9876543210fedcba9876543210/blur.jpg"
OLD_LAYOUT = "api-svc/characters/5/gallery/abc/original.mp4"
WINDOW = 43200


def _b64_pem(private_key) -> str:
    pem = private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return base64.b64encode(pem).decode()


@pytest.fixture(scope="module")
def private_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def signed(monkeypatch, private_key):
    s = get_settings()
    monkeypatch.setattr(s, "cdn_base_url", CDN, raising=False)
    monkeypatch.setattr(s, "media_signing_key_id", KEY_ID, raising=False)
    monkeypatch.setattr(
        s, "media_signing_private_key", type(s.media_signing_private_key)(_b64_pem(private_key)), raising=False
    )
    monkeypatch.setattr(s, "media_signing_window_seconds", WINDOW, raising=False)


def _cf_b64decode(value: str) -> bytes:
    return base64.b64decode(value.replace("-", "+").replace("_", "=").replace("~", "/"))


def test_protected_url_carries_a_signature_cloudfront_can_verify(signed, private_key):
    url = storage.media_url(PROTECTED)
    parts = urlsplit(url)
    query = parse_qs(parts.query)

    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == f"{CDN}/{PROTECTED}"
    assert query["Key-Pair-Id"] == [KEY_ID]
    expires = int(query["Expires"][0])

    policy = json.dumps(
        {
            "Statement": [
                {
                    "Resource": f"{CDN}/{PROTECTED}",
                    "Condition": {"DateLessThan": {"AWS:EpochTime": expires}},
                }
            ]
        },
        separators=(",", ":"),
    ).encode()
    # 서명이 다른 경로나 다른 만료 시각의 것이면 여기서 InvalidSignature 가 난다.
    private_key.public_key().verify(
        _cf_b64decode(query["Signature"][0]), policy, padding.PKCS1v15(), hashes.SHA1()
    )


def test_public_prefix_is_never_signed(signed):
    assert storage.media_url(PUBLIC) == f"{CDN}/{PUBLIC}"


def test_everything_outside_the_public_prefix_is_signed(signed):
    """옛 구조 키도, 캐릭터 자산이 아닌 것(tts)도 — 공개 목록에 없으면 서명한다."""
    for key in (OLD_LAYOUT, "api-svc/tts/voice/abc.mp3", "api-svc/publicity/x.jpg"):
        assert "Signature=" in storage.media_url(key), key


def test_without_a_signing_key_the_url_is_plain(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "cdn_base_url", CDN, raising=False)
    monkeypatch.setattr(s, "media_signing_key_id", "", raising=False)
    assert storage.media_url(OLD_LAYOUT) == f"{CDN}/{OLD_LAYOUT}"


def test_same_window_gives_the_same_url(signed):
    start = 1_760_000_000
    off = __import__("zlib").crc32(PROTECTED.encode()) % WINDOW
    # 이 키의 구간 시작으로 맞춘다.
    window_start = ((start + off) // WINDOW) * WINDOW - off
    url = f"{CDN}/{PROTECTED}"
    first = signing.sign(url, PROTECTED, now=window_start)
    assert signing.sign(url, PROTECTED, now=window_start + WINDOW - 1) == first
    assert signing.sign(url, PROTECTED, now=window_start + WINDOW) != first


def test_validity_is_between_one_and_two_windows():
    for now in range(1_760_000_000, 1_760_000_000 + 2 * WINDOW, 977):
        remaining = signing.expires_at(PROTECTED, now, WINDOW) - now
        assert WINDOW < remaining <= 2 * WINDOW


def test_window_boundaries_differ_between_keys():
    """모든 주소가 같은 순간에 바뀌면 클라이언트 캐시가 한꺼번에 빗나간다."""
    now = 1_760_000_000
    boundaries = {signing.expires_at(f"api-svc/protected/characters/1/{i}/original.mp4", now, WINDOW) for i in range(50)}
    assert len(boundaries) > 25


def test_non_rsa_key_is_rejected(monkeypatch):
    """ECDSA 서명은 매번 달라 같은 객체의 주소가 요청마다 바뀐다."""
    s = get_settings()
    monkeypatch.setattr(s, "cdn_base_url", CDN, raising=False)
    monkeypatch.setattr(s, "media_signing_key_id", "KEC", raising=False)
    monkeypatch.setattr(
        s,
        "media_signing_private_key",
        type(s.media_signing_private_key)(_b64_pem(ec.generate_private_key(ec.SECP256R1()))),
        raising=False,
    )
    with pytest.raises(ValueError, match="RSA"):
        storage.media_url(PROTECTED)


_PROD = {
    "debug": False,
    "jwt_secret": "x" * 40,
    "allowed_hosts": "api.example.test",
    "aws_s3_bucket": "bucket",
    "cdn_base_url": CDN,
}


def test_production_refuses_to_boot_without_a_signing_key():
    with pytest.raises(ValueError, match="MEDIA_SIGNING"):
        Settings(_env_file=None, **_PROD)


def test_production_boots_with_a_signing_key():
    Settings(_env_file=None, **_PROD, media_signing_key_id=KEY_ID, media_signing_private_key="cGVt")
