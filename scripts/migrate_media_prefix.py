"""립싱크 매니페스트 본문을 서비스 접두사(`api-svc/`) 키로 다시 써서 새 위치에 올린다.

미디어 객체를 `characters/...` → `api-svc/characters/...` 로 옮길 때(infra v3/006) 대부분은
`aws s3 cp --recursive` 로 끝나지만, 립싱크 `manifest.json` 은 **본문 안에** 키를 품는다 —
`call_clip_key` 가 대응 통화 클립의 `file_store.key` 와 **같은 문자열이어야** 등록 스크립트
(`register_lipsync.py`)가 역참조한다. 그래서 매니페스트만은 복사 대신 본문을 고쳐 새 키에 새
객체로 올린다(옛 키에 덮어쓰지 않는다 — 객체는 1년 immutable 캐시라 같은 키의 본문을 바꾸면
엣지가 옛 본문을 계속 준다).

    uv run python -m scripts.migrate_media_prefix            # 무엇을 바꿀지만 출력
    uv run python -m scripts.migrate_media_prefix --apply    # 새 키에 업로드

옛 루트 접두사에서 목록을 읽고 CDN 으로 본문을 받는다(옛 접두사가 CDN 정책에 아직 있어야 한다 —
v3/006 §순서 5). 업로드는 `.env` 의 자격(정적 키 또는 로컬 프로필)으로 한다.
멱등: 새 키에 이미 객체가 있으면 건너뛴다.
"""

from __future__ import annotations

import json
import sys
import urllib.request

from app.clients import build_s3_client
from app.config import get_settings
from app.services.storage import s3

LEGACY_ROOT = "characters/"


def _list_legacy_manifests(client) -> list[str]:
    bucket = get_settings().aws_s3_bucket
    keys: list[str] = []
    token: str | None = None
    while True:
        kwargs = {"Bucket": bucket, "Prefix": LEGACY_ROOT, "MaxKeys": 1000}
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


def _prefixed(value: str) -> str:
    if value.startswith(f"{s3.SERVICE_PREFIX}/"):
        return value
    return s3.service_key(value)


def _rewrite(manifest: dict) -> tuple[dict, list[str]]:
    """본문 안의 옛 루트 키를 전부 서비스 접두사 키로. 바뀐 필드 이름을 함께 돌려준다."""
    changed: list[str] = []

    def walk(node, path: str):
        if isinstance(node, dict):
            return {k: walk(v, f"{path}.{k}" if path else k) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v, f"{path}[{i}]") for i, v in enumerate(node)]
        if isinstance(node, str) and node.startswith(LEGACY_ROOT):
            changed.append(path)
            return _prefixed(node)
        return node

    return walk(manifest, ""), changed


def main(apply: bool) -> int:
    # 진입점이 외부 클라이언트를 만든다(ADR-0035 X3).
    s3_client = build_s3_client(get_settings())
    keys = _list_legacy_manifests(s3_client)
    print(f"옛 접두사의 매니페스트 {len(keys)}개 발견\n")
    uploaded = skipped = 0
    for key in keys:
        new_key = _prefixed(key)
        if s3.exists(s3_client, new_key):
            skipped += 1
            print(f"  = 이미 있음  {new_key}")
            continue
        with urllib.request.urlopen(s3.media_url(key), timeout=30) as res:
            manifest = json.load(res)
        rewritten, changed = _rewrite(manifest)
        print(f"  + {new_key}  ({len(changed)}개 필드: {', '.join(changed[:3])}{' …' if len(changed) > 3 else ''})")
        if apply:
            body = json.dumps(rewritten, ensure_ascii=False, indent=2).encode("utf-8")
            s3.put_bytes(s3_client, key=new_key, content=body, content_type="application/json")
        uploaded += 1
    print(f"\n업로드 {uploaded} · 이미 있음 {skipped}")
    if not apply:
        print("실제로 올리려면 --apply")
    return 0


if __name__ == "__main__":
    raise SystemExit(main("--apply" in sys.argv))
