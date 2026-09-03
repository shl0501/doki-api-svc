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

#: 분류가 감정을 못 정했을 때의 바닥값.
#:
#: 처음에는 전부 중립으로 못 박았는데, 통화 중 발화는 voice 가 문장마다 감정을
#: 골라 읽게 되면서 첫 마디만 밋밋하게 남았다. 같은 분류기(/classify)에 물어
#: 첫 마디도 같은 결로 읽는다. 연출 판단을 이 스크립트가 하는 게 아니라,
#: 통화 중과 같은 판단자에게 맡기는 것이다.
FALLBACK_EMOTION = "neutral"


async def _pick_emotion(client, base: str, headers: dict, voice_set: str, line: str) -> str:
    """이 첫 마디를 어떤 감정으로 읽을지, 통화 중과 같은 분류기에 묻는다.

    여러 문장이면 줄마다 감정이 나온다. 평가 합성은 한 감정으로 통째로 읽으므로
    **첫 줄의 감정**을 쓴다 — 첫 마디의 인상은 첫 문장이 정한다.
    실패하면 중립으로 떨어진다. 분류가 안 된다고 음성을 못 만들 이유는 없다.
    """
    try:
        res = await client.post(
            f"{base}/api/v1/classify",
            headers=headers,
            json={"voice_id": voice_set, "text": line},
        )
        if res.status_code != 200:
            return FALLBACK_EMOTION
        lines = res.json().get("lines") or []
        if not lines:
            return FALLBACK_EMOTION
        # 감정은 selected_profile_id 에 온다. 응답의 emotion 키는 이름만 남은
        # 빈 자리다(destructure 가 profile_id 만 벗겨 낸다).
        first = lines[0]
        return (
            first.get("selected_profile_id")
            or first.get("primary_emotion")
            or FALLBACK_EMOTION
        )
    except Exception:  # noqa: BLE001 — 분류 실패가 합성을 막으면 안 된다
        return FALLBACK_EMOTION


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

                emotion = await _pick_emotion(client, base, headers, voice_set, line)
                res = await client.post(
                    f"{base}/api/v1/tts/evaluation",
                    headers=headers,
                    json={"voice_id": voice_set, "emotion": emotion, "text": line},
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
                print(f"  {tag:22} 만듦 {len(res.content) // 1024}KB [{emotion}]  {line[:24]}")
                made += 1

    print(f"\n만듦 {made} · 그대로 {skipped} · 실패 {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
