"""단계별 첫 대사를 미리 합성해 S3 에 올리고 그 주소를 DB 에 적는다.

첫 소리까지 9~11 초가 걸리는데 대부분이 이 한 줄을 합성하는 시간이다. 그런데 첫
대사는 단계마다 고정된 문구라 매번 새로 만들 이유가 없다. 미리 만들어 두면 통화가
열리는 순간 바로 튼다.

    uv run python -m scripts.build_opening_audio            # 낡은 것만
    uv run python -m scripts.build_opening_audio --all      # 전부 다시
    uv run python -m scripts.build_opening_audio --dry-run  # 무엇을 만들지만 보기

`opening_line` 을 고치면 소리가 낡는다. `opening_audio_line` 에 그때 쓴 문구를 함께
적어 두므로, 두 값이 다르면 다시 만들 대상으로 잡힌다 — 낡은 채로 두면 화면과
소리가 다른 말을 한다.
"""

from __future__ import annotations

import argparse
import asyncio
import sys

import httpx
from sqlalchemy import select

from app.config import get_settings
from app.db.session import AsyncSessionLocal
from app.models.character.character import Character
from app.models.character.character_stage import CharacterStage
from app.models.media.voice import Voice
from app.services.storage import s3

#: 첫 마디는 인사다. 감정 프로필은 담담한 것으로 고정한다 — 단계마다 다른 감정을
#: 고르기 시작하면 이 스크립트가 연출을 판단하게 되고, 그건 문구를 쓰는 사람 몫이다.
PROFILE_ID = "neutral"


async def _rows(db) -> list[tuple]:
    got = await db.execute(
        select(
            CharacterStage.character_id,
            CharacterStage.stage_no,
            CharacterStage.opening_line,
            CharacterStage.opening_audio_line,
            CharacterStage.opening_audio_url,
            Character.handle,
            Voice.voice_set,
        )
        .join(Character, Character.id == CharacterStage.character_id)
        .join(Voice, Voice.id == Character.voice_id)
        .where(CharacterStage.opening_line.is_not(None))
        .order_by(CharacterStage.character_id, CharacterStage.stage_no)
    )
    return list(got.all())


def _needs_build(line: str, made_from: str | None, url: str | None, force: bool) -> bool:
    if force:
        return True
    #: 소리가 없거나, 그 소리를 만든 문구가 지금 문구와 다르면 다시 만든다.
    return not url or made_from != line


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--all", action="store_true", help="낡지 않은 것도 다시 만든다")
    parser.add_argument("--dry-run", action="store_true", help="만들지 않고 대상만 센다")
    args = parser.parse_args(argv)

    settings = get_settings()
    base = settings.voice_service_url.rstrip("/")
    if not base:
        print("VOICE_SERVICE_URL 이 비어 있다", file=sys.stderr)
        return 2
    if not args.dry_run and not s3.s3_enabled():
        print("S3 설정이 없다 — 올릴 곳이 없다", file=sys.stderr)
        return 2

    headers = {}
    if settings.voice_service_token.strip():
        headers["Authorization"] = f"Bearer {settings.voice_service_token.strip()}"

    made = skipped = failed = 0
    async with AsyncSessionLocal() as db:
        rows = await _rows(db)
        async with httpx.AsyncClient(timeout=120) as client:
            for cid, stage_no, line, made_from, url, handle, voice_set in rows:
                tag = f"{handle}/{stage_no}"
                if not _needs_build(line, made_from, url, args.all):
                    skipped += 1
                    continue
                if not voice_set:
                    print(f"  {tag:22} 건너뜀 — 성우 미지정")
                    failed += 1
                    continue
                if args.dry_run:
                    print(f"  {tag:22} 만들 것: {line[:32]}")
                    made += 1
                    continue

                res = await client.post(
                    f"{base}/api/v1/tts/evaluation",
                    headers=headers,
                    json={"set": voice_set, "profile_id": PROFILE_ID, "text": line},
                )
                if res.status_code != 200:
                    print(f"  {tag:22} 실패 {res.status_code} {res.text[:120]}")
                    failed += 1
                    continue

                # put_bytes 는 이미 공개 URL 을 돌려준다. 여기서 public_url 을 또
                # 씌우면 주소가 두 번 붙는다.
                url = s3.put_bytes(
                    key=f"characters/{cid}/openings/stage-{stage_no}.mp3",
                    content=res.content,
                    content_type="audio/mpeg",
                )
                await db.execute(
                    CharacterStage.__table__.update()
                    .where(
                        CharacterStage.character_id == cid,
                        CharacterStage.stage_no == stage_no,
                    )
                    .values(opening_audio_url=url, opening_audio_line=line)
                )
                await db.commit()
                print(f"  {tag:22} 만듦 {len(res.content) // 1024}KB  {line[:28]}")
                made += 1

    print(f"\n만듦 {made} · 그대로 {skipped} · 실패 {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
