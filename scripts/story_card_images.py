"""만남 전 이야기의 사진을 미디어로 등록하고 행에 연결한다(ADR-0032).

이야기 행(`character_stage_intro_panel`·`character_stage_intro_page`)은 사진을 `image_url` 로
들고 있었고 API 는 그 문자열을 그대로 내려줬다. 그 주소는 환경 밖의 옛 CDN 을 가리키는 절대
URL 이라, 이 서비스의 버킷·CDN·키 규약 어느 것도 거치지 않았다(docs/tech-debt.md S2).

이제 사진도 다른 미디어와 같은 길로 간다.

    행.image_media_id -> media -> file_store.key -> storage.media_url()

`image_url` 은 남지만 내려주는 주소가 아니라 **원천 이름**이다 — 묶음 파일·시드·마이그레이션이
"어느 그림인가"를 적는 자리다. 이 모듈이 그 이름으로 미디어를 찾거나 만들어 `image_media_id` 를
채운다. 이름에서 호스트를 떼면 옛 구조의 키(`api-svc/characters/{id}/stage_intro/{md5}/original.png`)
이고, 그것이 다른 적재 도구와 같은 판별 값(`file_store.source_ref`)이 된다.

그림의 바이트는 둘 중 한 곳에서 온다.
1. 레포의 `data/stage_intro_uploads/<캐릭터 id>-<md5>.png` — 새로 만든 컷.
2. 이 환경 버킷의 옛 자리(원천 이름과 같은 키) — 전에 올라간 컷.
둘 다 없으면 멈춘다. 연결되지 않은 사진은 앱에 빈 자리로 나가므로 조용히 넘기지 않는다.

이야기 행은 배포마다 통째로 다시 쓰이므로(`load_stage_intro_panels`) 이 연결도 배포마다 다시
한다. 미디어는 한 번만 만들어지고 그 뒤로는 찾기만 한다.
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import insert, select, update
from sqlalchemy.engine import Connection

from app.models.character.character_stage_intro_page import CharacterStageIntroPage
from app.models.character.character_stage_intro_panel import CharacterStageIntroPanel
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.services.storage import keys, placement

KIND = "story_card"
UPLOADS = Path(__file__).resolve().parents[1] / "data" / "stage_intro_uploads"
_CONTENT_TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp"}
_TABLES = (CharacterStageIntroPanel, CharacterStageIntroPage)


def source_name(image: str) -> str:
    """행에 적힌 그림 이름 -> 원천 이름. 절대 URL 이면 호스트를 뗀다(어느 CDN 이었는지는 이름이 아니다)."""
    path = urlsplit(image).path if "://" in image else image
    return path.lstrip("/")


def _local_file(name: str) -> Path | None:
    character_id = keys.character_id_of(name)
    parts = name.split("/")
    if character_id is None or len(parts) < 2:
        return None
    path = UPLOADS / f"{character_id}-{parts[-2]}{Path(parts[-1]).suffix}"
    return path if path.is_file() else None


def _ensure_media(conn: Connection, name: str, *, dry_run: bool, s3_client) -> int | None:
    """이 원천의 미디어. 없으면 그림을 공개 자산으로 올리고 만든다. dry-run 에서 아직 없으면 None."""
    from app.services.storage import s3

    ref = placement.scoped_ref(name, KIND)
    found = conn.execute(placement.find(ref)).first()
    if found is not None:
        return found.media_id

    character_id = keys.character_id_of(name)
    ext = Path(name).suffix.lstrip(".").lower()
    if character_id is None or ext not in _CONTENT_TYPES:
        raise RuntimeError(f"story image name is not a character asset: {name}")
    local = _local_file(name)
    if local is None and not s3.exists(s3_client, name):
        raise RuntimeError(
            f"story image source missing: {name} "
            f"(neither data/stage_intro_uploads nor the bucket has it)"
        )
    if dry_run:
        print(f"story image: 등록 예정 {name}")
        return None
    body: Path | bytes = local if local is not None else s3.get_bytes(s3_client, name)
    rows = placement.upload_asset(
        character_id,
        KIND,
        [placement.SourceFile("original", ext, ref, _CONTENT_TYPES[ext], body)],
        s3_client=s3_client,
    )
    media_id = conn.execute(
        insert(Media).values(media_type="image", status="ready").returning(Media.id)
    ).scalar_one()
    conn.execute(insert(FileStore), [{**row, "media_id": media_id} for row in rows])
    return media_id


def link_story_images(conn: Connection, *, s3_client, dry_run: bool = False) -> int:
    """사진이 있는데 미디어에 연결되지 않은 이야기 행을 전부 연결한다. 연결한 행 수를 돌려준다."""
    linked = 0
    media_by_name: dict[str, int | None] = {}
    for table in _TABLES:
        rows = conn.execute(
            select(table.id, table.image_url).where(
                table.image_url.isnot(None), table.image_media_id.is_(None)
            )
        ).all()
        for row_id, image in rows:
            name = source_name(image)
            if name not in media_by_name:
                media_by_name[name] = _ensure_media(
                    conn, name, dry_run=dry_run, s3_client=s3_client
                )
            media_id = media_by_name[name]
            if media_id is None:
                continue
            conn.execute(update(table).where(table.id == row_id).values(image_media_id=media_id))
            linked += 1
    print(f"story image: 행 {linked}개 연결 (그림 {len(media_by_name)}장)")
    return linked
