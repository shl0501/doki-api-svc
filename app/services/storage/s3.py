from __future__ import annotations

import mimetypes
import os
from uuid import uuid4

from app.config import get_settings


class StorageError(Exception):
    """S3 미설정·업로드·삭제 실패 등 스토리지 계층 오류."""


def s3_enabled() -> bool:
    s = get_settings()
    return bool(
        s.aws_access_key_id.strip()
        and s.aws_secret_access_key.strip()
        and s.aws_s3_bucket.strip()
    )


def _client():
    try:
        import boto3
    except ImportError as exc:  # pragma: no cover - 의존성 미설치 방어
        raise StorageError("boto3가 설치되어 있지 않습니다. `uv sync`를 실행하세요.") from exc

    s = get_settings()
    return boto3.client(
        "s3",
        region_name=s.aws_s3_region,
        aws_access_key_id=s.aws_access_key_id,
        aws_secret_access_key=s.aws_secret_access_key,
    )


def _prefix() -> str:
    return get_settings().aws_s3_prefix.strip().strip("/")


def build_key(filename: str) -> str:
    """원본 파일명 대신 UUID 키를 생성한다(한글 파일명·덮어쓰기·CDN 캐시 문제 회피)."""
    ext = os.path.splitext(filename)[1].lower()
    name = f"{uuid4().hex}{ext}"
    prefix = _prefix()
    return f"{prefix}/{name}" if prefix else name


def public_url(key: str) -> str:
    """CDN(CloudFront) 공개 URL. CDN 미설정 시 S3 리전 엔드포인트로 폴백."""
    s = get_settings()
    key = key.lstrip("/")
    if s.cdn_base_url.strip():
        return f"{s.cdn_base_url.rstrip('/')}/{key}"
    return f"https://{s.aws_s3_bucket}.s3.{s.aws_s3_region}.amazonaws.com/{key}"


def _guess_type(filename: str, fallback: str | None) -> str:
    if fallback:
        return fallback
    guessed, _ = mimetypes.guess_type(filename)
    return guessed or "application/octet-stream"


def upload_image(*, content: bytes, filename: str, content_type: str | None = None) -> dict:
    if not s3_enabled():
        raise StorageError("S3가 설정되지 않았습니다(.env의 AWS_* 값 확인).")

    from botocore.exceptions import BotoCoreError, ClientError

    key = build_key(filename)
    try:
        _client().put_object(
            Bucket=get_settings().aws_s3_bucket,
            Key=key,
            Body=content,
            ContentType=_guess_type(filename, content_type),
        )
    except (ClientError, BotoCoreError) as exc:
        raise StorageError(str(exc)) from exc

    return {"key": key, "url": public_url(key)}


def list_images() -> list[dict]:
    if not s3_enabled():
        raise StorageError("S3가 설정되지 않았습니다(.env의 AWS_* 값 확인).")

    from botocore.exceptions import BotoCoreError, ClientError

    prefix = _prefix()
    kwargs = {"Bucket": get_settings().aws_s3_bucket}
    if prefix:
        kwargs["Prefix"] = f"{prefix}/"

    try:
        resp = _client().list_objects_v2(**kwargs)
    except (ClientError, BotoCoreError) as exc:
        raise StorageError(str(exc)) from exc

    items = []
    for obj in resp.get("Contents", []):
        key = obj["Key"]
        if key.endswith("/"):
            continue
        items.append(
            {
                "key": key,
                "url": public_url(key),
                "size": obj.get("Size", 0),
                "last_modified": obj["LastModified"].isoformat() if obj.get("LastModified") else None,
            }
        )
    items.sort(key=lambda x: x["last_modified"] or "", reverse=True)
    return items


def delete_object(key: str) -> None:
    if not s3_enabled():
        raise StorageError("S3가 설정되지 않았습니다(.env의 AWS_* 값 확인).")

    from botocore.exceptions import BotoCoreError, ClientError

    try:
        _client().delete_object(Bucket=get_settings().aws_s3_bucket, Key=key)
    except (ClientError, BotoCoreError) as exc:
        raise StorageError(str(exc)) from exc
