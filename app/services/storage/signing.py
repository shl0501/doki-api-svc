"""미디어 주소 서명 — CloudFront 서명 주소(canned policy).

접근 통제의 정본은 여기다. 원본은 서명이 붙은 주소로만 열리고(infra v3/009), 서명은 "이 사람은
이 항목을 봐도 된다"고 판단한 코드가 `media_url()` 을 부르는 순간에만 붙는다. 주소를 알거나
유도해도 서명이 없으면 CDN 이 403 을 준다.

만료 시각은 구간에 맞춘다. 요청마다 "지금 + N시간"으로 하면 같은 객체의 주소가 매번 달라져
전체 URL 을 키로 쓰는 클라이언트 캐시(Android Coil·Media3, iOS 쇼츠 캐시, 브라우저 HTTP 캐시)가
전부 빗나간다. 구간 안에서는 같은 객체에 같은 주소가 나온다 — RSA PKCS#1 v1.5 서명은 결정적이라
태스크가 여러 개여도 같다(ECDSA 는 매번 달라서 못 쓴다).
"""

from __future__ import annotations

import base64
import zlib
from datetime import datetime, timezone
from functools import lru_cache

from app.config import get_settings


def signing_enabled() -> bool:
    s = get_settings()
    return bool(s.media_signing_key_id.strip() and s.media_signing_private_key.get_secret_value().strip())


def expires_at(key: str, now: int, window: int) -> int:
    """`key` 의 서명 만료 시각(epoch 초). 유효 시간은 `window`~`2*window`, 주소는 `window` 동안 같다.

    구간 경계를 키마다 다르게 민다(`off`). 모든 주소가 같은 순간에 바뀌면 그때 클라이언트 캐시가
    한꺼번에 빗나가고 서명 계산도 몰린다.
    """
    off = zlib.crc32(key.encode()) % window
    return ((now + off) // window + 2) * window - off


@lru_cache(maxsize=4)
def _signer(key_id: str, private_key_b64: str):
    from botocore.signers import CloudFrontSigner
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa

    private_key = serialization.load_pem_private_key(base64.b64decode(private_key_b64), password=None)
    if not isinstance(private_key, rsa.RSAPrivateKey):
        raise ValueError("MEDIA_SIGNING_PRIVATE_KEY must be an RSA key (signatures must be deterministic)")

    def rsa_sign(message: bytes) -> bytes:
        # CloudFront 서명 주소는 SHA-1 을 요구한다.
        return private_key.sign(message, padding.PKCS1v15(), hashes.SHA1())  # noqa: S303

    return CloudFrontSigner(key_id, rsa_sign)


@lru_cache(maxsize=16384)
def _signed(url: str, expires: int, key_id: str, private_key_b64: str) -> str:
    return _signer(key_id, private_key_b64).generate_presigned_url(
        url, date_less_than=datetime.fromtimestamp(expires, tz=timezone.utc)
    )


def sign(url: str, key: str, *, now: int) -> str:
    """`url`(= CDN 주소, 쿼리 없음)에 서명을 붙인다. 서명 설정이 없으면 그대로 돌려준다."""
    s = get_settings()
    key_id = s.media_signing_key_id.strip()
    private_key_b64 = s.media_signing_private_key.get_secret_value().strip()
    if not (key_id and private_key_b64):
        return url
    expires = expires_at(key, now, s.media_signing_window_seconds)
    return _signed(url, expires, key_id, private_key_b64)
