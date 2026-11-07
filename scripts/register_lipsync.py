"""S3 에 올라와 있는 립싱크 세그먼트 세트를 DB 에 등록한다.

파이프라인이 `api-svc/characters/{id}/lipsync/{clip_key}/` 아래에 이미 만들어 둔 것들이 있는데
DB 에는 등록되어 있지 않아 API 가 내려줄 방법이 없었다. 이 스크립트가 그 연결을 만든다.

세그먼트 파일을 낱개로 등록하지 않는다. 한 세트가 49개(init + silent 24 + talking 24)라
20세트면 980행이 되는데, 그 목록은 이미 `manifest.json` 안에 바이트 크기까지 들어 있다.
**매니페스트 한 건만 등록하고 나머지는 클라이언트가 매니페스트를 보고 조립한다.**

붙는 자리는 대응하는 통화 클립의 `media` 다 — 매니페스트의 `call_clip_key` 는 그 클립의
원천 이름(`file_store.source_ref`, 옛 구조의 키와 같은 문자열)이라 그대로 역참조된다. 클립의
저장 키는 무작위 자리로 옮겨 가므로(ADR-0032) 키로는 찾지 않는다.

등록하는 행의 `source_ref` 는 매니페스트가 파이프라인에서 놓인 자리이고, `key` 도 일단 같은
자리다 — 이 스크립트는 올리지 않고 이미 있는 객체를 가리키기만 한다. 세트를 새 구조의 보호
자산으로 옮기는 일은 여기서 하지 않는다: 매니페스트 본문이 세그먼트 키를 품고 있어, 옮기려면
세그먼트 49개 복사와 본문 다시 쓰기가 함께 가야 한다(이전 잡 `scripts.relocate_media` 의 몫).

    uv run python scripts/register_lipsync.py          # 무엇을 할지만 출력
    uv run python scripts/register_lipsync.py --apply  # 실제 등록
"""

from __future__ import annotations

import asyncio
import json
import sys

from sqlalchemy import select

from app.clients import build_s3_client
from app.config import get_settings
from app.db.session import AsyncSessionLocal
from app.models.media.file_store import FileStore
from app.services.storage import s3

#: 립싱크 세트를 가리키는 variant. 값 자체가 매니페스트 파일 key 다.
LIPSYNC_MANIFEST = "lipsync_manifest"


def _list_manifest_keys(client) -> list[str]:
    """버킷을 훑어 립싱크 매니페스트 key 를 모은다."""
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


def _read_manifest(client, key: str) -> dict:
    return json.loads(s3.get_bytes(client, key))


async def main(apply: bool) -> int:
    # 진입점이 외부 클라이언트를 만든다(ADR-0035 X3).
    s3_client = build_s3_client(get_settings())
    keys = _list_manifest_keys(s3_client)
    print(f"매니페스트 {len(keys)}개 발견\n")

    added = skipped = orphan = 0
    async with AsyncSessionLocal() as db:
        for key in keys:
            manifest = _read_manifest(s3_client, key)
            call_key = manifest.get("call_clip_key")

            # 매니페스트가 가리키는 통화 클립을 찾는다. 그 클립의 media 에 매달아야
            # "이 idle 의 립싱크"라는 관계가 선다.
            media_id = await db.scalar(
                select(FileStore.media_id).where(FileStore.source_ref == call_key).limit(1)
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
                        source_ref=key,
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
