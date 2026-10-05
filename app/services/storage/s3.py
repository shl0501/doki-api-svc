from __future__ import annotations

import os

from app.config import get_settings

# 자산은 내용이 바뀌면 키(assetId)가 바뀌므로 같은 키의 내용은 변하지 않는다 —
# 영구 캐싱이 안전하다. 이 헤더가 없으면 iOS URLCache 가 보관 기간을 추측하고
# 매번 "아직 유효한가"를 되묻는 왕복이 생긴다.
CACHE_CONTROL = "public, max-age=31536000, immutable"

#: 이 서비스가 소유하는 객체의 최상위 접두사. 환경의 미디어 버킷은 하나이고 서비스는 버킷이
#: 아니라 접두사로 갈린다(infra v3/006, ADR-0007) — 접두사 = 메타데이터(file_store)를 소유한
#: 서비스 이름. 환경 설정이 아니라 상수인 이유: 환경마다 다를 이유가 없고, 설정으로 두면
#: 비거나 어긋난 값이 조용히 다른 배치를 만든다. IAM·CDN 공개 범위도 이 접두사로 잘려 있어
#: 다른 접두사에 쓰면 403 이다.
SERVICE_PREFIX = "api-svc"


class StorageError(Exception):
    """S3 미설정·업로드·삭제 실패 등 스토리지 계층 오류."""


def service_key(*parts: str) -> str:
    """이 서비스 소유 접두사 아래의 객체 키를 만든다. `service_key("tts", voice, name)`."""
    tail = "/".join(p.strip("/") for p in parts if p)
    return f"{SERVICE_PREFIX}/{tail}"


def _assert_owned(key: str) -> None:
    """쓰기 대상 키가 우리 접두사 아래인지. 규약 밖 키는 IAM 이 403 을 내기 전에 여기서 막는다."""
    if not key.startswith(f"{SERVICE_PREFIX}/"):
        raise StorageError(f"키는 '{SERVICE_PREFIX}/' 아래여야 합니다: {key}")


def s3_enabled() -> bool:
    """버킷 이름만 있으면 켜진다. 자격은 정적 키(.env)거나 실행 역할(태스크 역할)이다."""
    return bool(get_settings().aws_s3_bucket.strip())


def _client():
    try:
        import boto3
        from botocore.config import Config
    except ImportError as exc:  # pragma: no cover - 의존성 미설치 방어
        raise StorageError("boto3가 설치되어 있지 않습니다. `uv sync`를 실행하세요.") from exc

    s = get_settings()
    kwargs: dict = {
        "region_name": s.aws_s3_region,
        "config": Config(
            connect_timeout=s.s3_connect_timeout_seconds,
            read_timeout=s.s3_read_timeout_seconds,
            retries={"max_attempts": s.s3_max_attempts, "mode": "standard"},
        ),
    }
    # 정적 키는 로컬 실행·S3 호환 스토리지용이다. 배포에서는 비워 두면 boto3 기본 자격 체인이
    # 태스크 역할을 탄다(infra 가 `api-svc/*` 접두사 권한을 그 역할에 준다).
    if s.aws_access_key_id.strip() and s.aws_secret_access_key.strip():
        kwargs["aws_access_key_id"] = s.aws_access_key_id.strip()
        kwargs["aws_secret_access_key"] = s.aws_secret_access_key.strip()
    # 엔드포인트를 주면 S3 호환 스토리지(R2·MinIO 등)로 붙는다. put/list/delete 는
    # 전부 S3 API 그대로라 호출부는 바뀌지 않는다.
    if s.aws_s3_endpoint_url.strip():
        kwargs["endpoint_url"] = s.aws_s3_endpoint_url.strip().rstrip("/")
    return boto3.client("s3", **kwargs)



def public_url(key: str) -> str:
    """읽기용 공개 URL. `CDN_BASE_URL + key` 조립이 정상 경로다.

    CDN 미설정 시 스토리지 엔드포인트로 폴백하지만, 버킷이 비공개면 그 URL 은 403 이다.
    API 는 200 에 URL 을 담아 돌려주므로 서버 로그에는 아무것도 안 남고 앱에서만
    영상이 안 나온다 — 환경을 새로 세팅할 때 CDN_BASE_URL 을 반드시 채운다.
    """
    s = get_settings()
    key = key.lstrip("/")
    # 객체가 아직 옛 자리에만 있는 환경에서 접두사를 떼어 준다(설명은 설정 주석 참고).
    # DB 의 키는 정본 그대로 두고 **읽는 순간에만** 바꾼다 — 저장된 값을 고치면
    # 시드를 다시 심을 때마다 되돌아온다.
    strip = s.cdn_strip_key_prefix.strip().lstrip("/")
    if strip:
        if not strip.endswith("/"):
            strip += "/"
        if key.startswith(strip):
            key = key[len(strip):]
    if s.cdn_base_url.strip():
        return f"{s.cdn_base_url.rstrip('/')}/{key}"
    # S3 호환 스토리지는 path-style(엔드포인트/버킷/키)로 조립한다.
    if s.aws_s3_endpoint_url.strip():
        endpoint = s.aws_s3_endpoint_url.strip().rstrip("/")
        return f"{endpoint}/{s.aws_s3_bucket}/{key}"
    return f"https://{s.aws_s3_bucket}.s3.{s.aws_s3_region}.amazonaws.com/{key}"



def _parse_key(key: str) -> dict | None:
    """api-svc/characters/{cid}/{category}/{assetId}/{variant}.{ext} 를 파싱. 규약 밖이면 None.

    `characters` 세그먼트 위치를 찾아 읽으므로 서비스 접두사 유무에 무관하다.
    """
    parts = key.split("/")
    try:
        i = parts.index("characters")
    except ValueError:
        return None
    if len(parts) < i + 5:
        return None
    cid, category, asset_id = parts[i + 1], parts[i + 2], parts[i + 3]
    variant = os.path.splitext(parts[i + 4])[0]
    return {"character_id": cid, "category": category, "asset_id": asset_id, "variant": variant}


def asset_id_from_key(key: str) -> str | None:
    meta = _parse_key(key)
    return meta["asset_id"] if meta else None



def exists(key: str) -> bool:
    """키가 이미 있는지. 캐시 적중 확인용이라 실패는 '없음'으로 본다."""
    if not s3_enabled():
        return False

    from botocore.exceptions import BotoCoreError, ClientError

    try:
        _client().head_object(Bucket=get_settings().aws_s3_bucket, Key=key)
        return True
    except (ClientError, BotoCoreError):
        return False


def get_bytes(key: str) -> bytes:
    """객체를 통째로 읽는다. 썸네일처럼 작은 파일을 가공할 때만 쓴다."""
    if not s3_enabled():
        raise StorageError("S3가 설정되지 않았습니다(.env의 AWS_S3_BUCKET 확인).")

    from botocore.exceptions import BotoCoreError, ClientError

    try:
        obj = _client().get_object(Bucket=get_settings().aws_s3_bucket, Key=key)
        return obj["Body"].read()
    except (ClientError, BotoCoreError) as exc:
        raise StorageError(str(exc)) from exc


def put_bytes(*, key: str, content: bytes, content_type: str) -> str:
    """키를 직접 지정해 올린다. characters/... 규약 밖의 자산(TTS 음성 등)용.

    키는 `service_key()` 로 만든 우리 접두사 아래여야 한다. 캐시 헤더를 붙인다 — 이 자산들은
    내용이 바뀌면 키(해시)가 바뀌므로 영구 캐싱이 안전하다.
    """
    if not s3_enabled():
        raise StorageError("S3가 설정되지 않았습니다(.env의 AWS_S3_BUCKET 확인).")
    _assert_owned(key)

    from botocore.exceptions import BotoCoreError, ClientError

    try:
        _client().put_object(
            Bucket=get_settings().aws_s3_bucket,
            Key=key,
            Body=content,
            ContentType=content_type,
            CacheControl=CACHE_CONTROL,
        )
    except (ClientError, BotoCoreError) as exc:
        raise StorageError(str(exc)) from exc

    return public_url(key)

