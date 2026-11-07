from __future__ import annotations

import time

from app.config import get_settings
from app.errors import InternalFailure
from app.services.storage import keys, signing

# 키는 불변이다 — 내용을 바꾸면 새 자산(새 키)이 된다. 그래서 영구 캐싱이 안전하다. 이 헤더가
# 없으면 iOS URLCache 가 보관 기간을 추측하고 매번 "아직 유효한가"를 되묻는 왕복이 생긴다.
# 서명 주소로만 여는 객체도 `public` 이다: `private` 로 쓰면 엣지(CloudFront)가 캐시하지 않는다.
# 엣지는 캐시 적중에도 요청마다 서명을 검증하므로 `public` 이어도 서명 없이는 열리지 않는다.
CACHE_CONTROL = "public, max-age=31536000, immutable"

#: 이 서비스가 소유하는 객체의 최상위 접두사. 환경의 미디어 버킷은 하나이고 서비스는 버킷이
#: 아니라 접두사로 갈린다(infra v3/006, ADR-0007) — 접두사 = 메타데이터(file_store)를 소유한
#: 서비스 이름. 환경 설정이 아니라 상수인 이유: 환경마다 다를 이유가 없고, 설정으로 두면
#: 비거나 어긋난 값이 조용히 다른 배치를 만든다. IAM·CDN 공개 범위도 이 접두사로 잘려 있어
#: 다른 접두사에 쓰면 403 이다.
SERVICE_PREFIX = keys.SERVICE_PREFIX


class StorageError(InternalFailure):
    """S3 미설정·업로드·삭제 실패 등 스토리지 계층 오류.

    라우트가 잡지 않아 지금까지 500 으로 나갔다. 그 상태를 지킨다. 실패 이유(키·S3 오류 문장)는
    `str(exc)` 로만 남기고 응답 문장에는 싣지 않는다.
    """

    code = "STORAGE_FAILED"
    default_message = "저장소 처리에 실패했습니다."

    def __init__(self, reason: str) -> None:
        super().__init__()
        self.args = (reason,)

    def __str__(self) -> str:
        return self.args[0]


def service_key(*parts: str) -> str:
    """이 서비스 소유 접두사 아래의 객체 키를 만든다. `service_key("tts", voice, name)`."""
    tail = "/".join(p.strip("/") for p in parts if p)
    return f"{SERVICE_PREFIX}/{tail}"


def _assert_owned(key: str) -> None:
    """쓰기 대상 키가 우리 접두사 아래인지. 규약 밖 키는 IAM 이 403 을 내기 전에 여기서 막는다."""
    if not key.startswith(f"{SERVICE_PREFIX}/"):
        raise StorageError(f"키는 '{SERVICE_PREFIX}/' 아래여야 합니다: {key}")


def _assert_placed(key: str) -> None:
    """새로 쓰는 키가 규약 안인지(ADR-0032). 캐릭터 자산은 `keys` 가 만든 키만 받는다.

    옛 구조(`api-svc/characters/…`)로 쓰면 등급도 없고 폴더 이름도 제멋대로인 객체가 다시 생긴다.
    TTS 캐시는 캐릭터 자산이 아니고 DB 행도 없어(키의 해시가 곧 조회 키다) 자기 이름공간에 둔다.
    """
    if keys.is_canonical(key) or key.startswith(f"{SERVICE_PREFIX}/tts/"):
        return
    raise StorageError(f"규약 밖 키입니다(app/services/storage/keys.py 로 만드세요): {key}")


def s3_enabled() -> bool:
    """버킷 이름만 있으면 켜진다. 자격은 정적 키(.env)거나 실행 역할(태스크 역할)이다."""
    return bool(get_settings().aws_s3_bucket.strip())


def s3_client_kwargs(settings) -> dict:
    """S3 boto3 클라이언트 인자. 시한은 여기서 싣는다.

    클라이언트는 진입점이 만든다(ADR-0035 X3, `app/clients.py` 의 `s3_client`). 아래 입출력
    함수는 그 클라이언트를 첫 인자로 받는다.
    """
    try:
        from botocore.config import Config
    except ImportError as exc:  # pragma: no cover - 의존성 미설치 방어
        raise StorageError("boto3가 설치되어 있지 않습니다. `uv sync`를 실행하세요.") from exc

    s = settings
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
    return kwargs


#: 서명 없이 열리는 접두사. 이 아래가 아닌 주소는 전부 서명한다(infra v3/009) — 기본이 서명이라
#: 새 종류의 자산이 생겨도 공개 쪽으로 새지 않는다.
PUBLIC_PREFIX = f"{SERVICE_PREFIX}/public/"


def media_url(key: str) -> str:
    """클라이언트에 내려줄 읽기 주소. 주소를 만드는 문은 이것 하나다.

    `api-svc/public/` 아래는 그대로, 나머지는 만료 시각이 있는 서명을 붙인다(`signing`). 그래서
    **볼 수 있다고 판단한 항목에만** 불러야 한다 — 잠긴 항목에 부르면 그 순간 열쇠를 건네는 것이다.

    CDN 미설정 시 스토리지 엔드포인트로 폴백하지만, 버킷이 비공개면 그 URL 은 403 이다.
    API 는 200 에 URL 을 담아 돌려주므로 서버 로그에는 아무것도 안 남고 앱에서만
    영상이 안 나온다 — 환경을 새로 세팅할 때 CDN_BASE_URL 을 반드시 채운다.
    """
    s = get_settings()
    key = key.lstrip("/")
    if s.cdn_base_url.strip():
        url = f"{s.cdn_base_url.rstrip('/')}/{key}"
        if key.startswith(PUBLIC_PREFIX):
            return url
        return signing.sign(url, key, now=int(time.time()))
    # S3 호환 스토리지는 path-style(엔드포인트/버킷/키)로 조립한다.
    if s.aws_s3_endpoint_url.strip():
        endpoint = s.aws_s3_endpoint_url.strip().rstrip("/")
        return f"{endpoint}/{s.aws_s3_bucket}/{key}"
    return f"https://{s.aws_s3_bucket}.s3.{s.aws_s3_region}.amazonaws.com/{key}"



def exists(client, key: str) -> bool:
    """키가 이미 있는지. 캐시 적중 확인용이라 실패는 '없음'으로 본다."""
    if not s3_enabled():
        return False

    from botocore.exceptions import BotoCoreError, ClientError

    try:
        client.head_object(Bucket=get_settings().aws_s3_bucket, Key=key)
        return True
    except (ClientError, BotoCoreError):
        return False


def get_bytes(client, key: str) -> bytes:
    """객체를 통째로 읽는다. 썸네일처럼 작은 파일을 가공할 때만 쓴다."""
    if not s3_enabled():
        raise StorageError("S3가 설정되지 않았습니다(.env의 AWS_S3_BUCKET 확인).")

    from botocore.exceptions import BotoCoreError, ClientError

    try:
        obj = client.get_object(Bucket=get_settings().aws_s3_bucket, Key=key)
        return obj["Body"].read()
    except (ClientError, BotoCoreError) as exc:
        raise StorageError(str(exc)) from exc


def put_bytes(client, *, key: str, content: bytes, content_type: str) -> str:
    """키를 직접 지정해 올린다. characters/... 규약 밖의 자산(TTS 음성 등)용.

    키는 `service_key()` 로 만든 우리 접두사 아래여야 한다. 캐시 헤더를 붙인다 — 이 자산들은
    내용이 바뀌면 키(해시)가 바뀌므로 영구 캐싱이 안전하다.
    """
    if not s3_enabled():
        raise StorageError("S3가 설정되지 않았습니다(.env의 AWS_S3_BUCKET 확인).")
    _assert_owned(key)
    _assert_placed(key)

    from botocore.exceptions import BotoCoreError, ClientError

    try:
        client.put_object(
            Bucket=get_settings().aws_s3_bucket,
            Key=key,
            Body=content,
            ContentType=content_type,
            CacheControl=CACHE_CONTROL,
        )
    except (ClientError, BotoCoreError) as exc:
        raise StorageError(str(exc)) from exc

    return media_url(key)


def copy(client, source_key: str, target_key: str) -> None:
    """버킷 안에서 객체를 복사한다(서버 쪽 복사 — 바이트가 이 프로세스를 거치지 않는다).

    콘텐츠 타입·캐시 헤더는 원본 것을 그대로 가져간다. 원본은 지우지 않는다.
    """
    if not s3_enabled():
        raise StorageError("S3가 설정되지 않았습니다(.env의 AWS_S3_BUCKET 확인).")
    _assert_owned(target_key)

    from botocore.exceptions import BotoCoreError, ClientError

    bucket = get_settings().aws_s3_bucket
    try:
        client.copy_object(
            Bucket=bucket,
            Key=target_key,
            CopySource={"Bucket": bucket, "Key": source_key},
            MetadataDirective="COPY",
        )
    except (ClientError, BotoCoreError) as exc:
        raise StorageError(f"{source_key} -> {target_key}: {exc}") from exc


def list_keys(client, prefix: str) -> list[str]:
    """접두사 아래의 키 전부. 립싱크 세트처럼 DB 에 낱개로 없는 파일 묶음을 다룰 때만 쓴다."""
    if not s3_enabled():
        raise StorageError("S3가 설정되지 않았습니다(.env의 AWS_S3_BUCKET 확인).")

    from botocore.exceptions import BotoCoreError, ClientError

    out: list[str] = []
    try:
        pages = client.get_paginator("list_objects_v2").paginate(
            Bucket=get_settings().aws_s3_bucket, Prefix=prefix
        )
        for page in pages:
            out.extend(obj["Key"] for obj in page.get("Contents", []))
    except (ClientError, BotoCoreError) as exc:
        raise StorageError(str(exc)) from exc
    return out
