"""S3 에 올라와 있는 립싱크 세그먼트 세트를 DB 에 등록한다.

파이프라인이 `api-svc/characters/{id}/lipsync/{clip_key}/` 아래에 이미 만들어 둔 것들이 있는데
DB 에는 등록되어 있지 않아 API 가 내려줄 방법이 없었다. 이 스크립트가 그 연결을 만든다.

세그먼트 파일을 낱개로 등록하지 않는다. 한 세트가 49개(init + silent 24 + talking 24)라
20세트면 980행이 되는데, 그 목록은 이미 `manifest.json` 안에 바이트 크기까지 들어 있다.
**매니페스트 한 건만 등록하고 나머지는 클라이언트가 매니페스트를 보고 조립한다.**

붙는 자리는 대응하는 통화 클립의 `media` 다 — 매니페스트의 `call_clip_key` 가 그 클립의
S3 key 라 그대로 역참조된다. 그래서 "이 idle 클립의 립싱크 세트"라는 관계가 조인 없이 선다.

    uv run python scripts/register_lipsync.py          # 무엇을 할지만 출력
    uv run python scripts/register_lipsync.py --apply  # 실제 등록
"""

from __future__ import annotations

import asyncio
import json
import sys
import urllib.request

from sqlalchemy import select

from app.config import get_settings
from app.db.session import AsyncSessionLocal
from app.models.media.file_store import FileStore
from app.services.storage import s3

#: 립싱크 세트를 가리키는 variant. 값 자체가 매니페스트 파일 key 다.
LIPSYNC_MANIFEST = "lipsync_manifest"


def _list_manifest_keys() -> list[str]:
    """버킷을 훑어 립싱크 매니페스트 key 를 모은다."""
    client = s3._client()  # noqa: SLF001 — 운영 스크립트라 내부 클라이언트를 그대로 쓴다
    bucket = get_settings().aws_s3_bucket
    keys: list[str] = []
    token: str | None = None
    while True:
        kwargs = {"Bucket": bucket, "Prefix": s3.service_key("characters") + "/", "MaxKeys": 1000}
        if token:
            kwargs["ContinuationToken"] = token
        page = client.list_objects_v2(**kwargs)
        keys += [
            o["Key"]
            for o in page.get("Contents", [])
            if o["Key"].endswith("/manifest.json") and "/lipsync/" in o["Key"]
        ]
        token = page.get("NextContinuationToken")
        if not token:
            return sorted(keys)


def _read_manifest(key: str) -> dict:
    """CDN 으로 읽는다. IAM 에 GetObject 가 없어 S3 직접 읽기는 403 이다."""
    with urllib.request.urlopen(s3.public_url(key), timeout=30) as res:
        return json.load(res)


async def main(apply: bool) -> int:
    keys = _list_manifest_keys()
    print(f"매니페스트 {len(keys)}개 발견\n")

    added = skipped = orphan = 0
    async with AsyncSessionLocal() as db:
        for key in keys:
            manifest = _read_manifest(key)
            call_key = manifest.get("call_clip_key")

            # 매니페스트가 가리키는 통화 클립을 찾는다. 그 클립의 media 에 매달아야
            # "이 idle 의 립싱크"라는 관계가 선다.
            media_id = await db.scalar(
                select(FileStore.media_id).where(FileStore.key == call_key)
            )
            if media_id is None:
                print(f"  ✗ 원본 클립 없음  {call_key}")
                orphan += 1
                continue

            exists = await db.scalar(
                select(FileStore.id).where(
                    FileStore.media_id == media_id,
                    FileStore.variant_type == LIPSYNC_MANIFEST,
                )
            )
            if exists is not None:
                skipped += 1
                continue

            label = f"ch{manifest['character_id']} s{manifest.get('stage')} {manifest['clip_key']}"
            print(f"  + {label:<24}{key}")
            if apply:
                db.add(
                    FileStore(
                        media_id=media_id,
                        variant_type=LIPSYNC_MANIFEST,
                        key=key,
                        # 세그먼트 총량이 아니라 매니페스트 자체 크기다. 세그먼트 크기는
                        # 매니페스트 안에 파일별로 들어 있다.
                        size_byte=len(json.dumps(manifest)),
                        length=int(manifest.get("duration_seconds") or 0),
                    )
                )
            added += 1

        if apply:
            await db.commit()

    print(f"\n등록 {added} · 이미 있음 {skipped} · 원본 못 찾음 {orphan}")
    if not apply:
        print("실제로 넣으려면 --apply")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main("--apply" in sys.argv)))
