"""Activate web calls after the published chat packs and Korean voices exist.

The web call flag already follows ``chat_enabled``.  Keep ``call_enabled`` off so
this rollout does not open the native-app call button for these characters.

Run separately after api-svc deployment, migrations, seed, and chat catalog checks.
"""

from __future__ import annotations

import os
from uuid import UUID

import httpx
import sqlalchemy as sa

from app.config import get_settings

HANDLES = (
    "yoon-chaerin",  # 남규리: handle predates the rename
    "kang-harin",
    "han-jiwoo",
    "yoon-seorin",
    "jung-daon",
)
# The seven Korean bundles in data/seed/content.json all use this published
# voice-svc Voice.  Use it for characters without a custom bundle; preserve any
# operator-assigned bundle already present in the environment.
DEFAULT_KOREAN_VOICE_ID = "61a12029-bc92-4753-97b5-1eb3c71b962c"


def _uuid(value: object) -> str:
    return str(UUID(str(value)))


def _check_catalog(
    base_url: str, character_uid: str, stages: list[tuple[int, str]], token: str
) -> None:
    try:
        response = httpx.get(
            f"{base_url.rstrip('/')}/v1/characters/{character_uid}",
            headers={
                "X-User-Id": "api-svc-web-call-activation",
                "X-RQC-Internal-Token": token,
            },
            timeout=8.0,
        )
        response.raise_for_status()
        catalog = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise RuntimeError(f"chat-svc catalog unavailable for {character_uid}: {exc}") from exc

    if not isinstance(catalog, dict) or catalog.get("characterUid") != character_uid:
        raise RuntimeError(f"chat-svc catalog identity mismatch for {character_uid}")
    if "ko" not in catalog.get("availableLocales", []):
        raise RuntimeError(f"chat-svc Korean pack missing for {character_uid}")
    chapters = catalog.get("chapters")
    if not isinstance(chapters, list):
        raise RuntimeError(f"chat-svc chapters missing for {character_uid}")
    by_number = {chapter.get("number"): chapter for chapter in chapters if isinstance(chapter, dict)}
    for stage_no, stage_uid in stages:
        chapter = by_number.get(stage_no)
        if (
            chapter is None
            or chapter.get("chapterUid") != stage_uid
            or chapter.get("kernelReady") is not True
        ):
            raise RuntimeError(
                f"chat-svc stage {stage_no} not published/ready for {character_uid}"
            )


def _stages_requiring_catalog(bind: sa.Connection, character_id: int) -> list[tuple[int, str]]:
    # An unpublished FREE_CHAT authoring slot has no live clips, so the public
    # character profile cannot offer it. Require its chat pack once clips go live.
    return [
        (row["stage_no"], _uuid(row["stage_uid"]))
        for row in bind.execute(
            sa.text("""
                SELECT stage.stage_no, stage.stage_uid
                  FROM character_stage AS stage
                 WHERE stage.character_id = :character_id
                   AND (
                       stage.mode <> 'FREE_CHAT'
                       OR EXISTS (
                           SELECT 1 FROM character_clip AS clip
                            WHERE clip.character_stage_id = stage.id
                              AND clip.status = 'live'
                       )
                   )
                 ORDER BY stage.stage_no
            """),
            {"character_id": character_id},
        ).mappings()
    ]


def activate() -> None:
    base_url = os.environ.get("CHAT_SVC_BASE_URL", "").strip()
    if not base_url:
        raise RuntimeError("CHAT_SVC_BASE_URL is required to activate web calls")
    settings = get_settings()
    token = settings.chat_svc_internal_token.strip()
    if not token:
        raise RuntimeError("CHAT_SVC_INTERNAL_TOKEN is required to activate web calls")

    engine = sa.create_engine(settings.database_url_sync)
    try:
        with engine.begin() as bind:
            _activate(bind, base_url, token)
    finally:
        engine.dispose()


def _activate(bind: sa.Connection, base_url: str, token: str) -> None:

    # Lock the intended rows so activation remains one atomic change.  Any
    # missing pack or voice aborts the job without exposing a broken call.
    characters = bind.execute(
        sa.text("""
            SELECT id, handle, character_uid, voice_id
              FROM character
             WHERE handle IN :handles
             ORDER BY handle FOR UPDATE
        """).bindparams(sa.bindparam("handles", expanding=True)),
        {"handles": HANDLES},
    ).mappings().all()
    found = {row["handle"] for row in characters}
    if found != set(HANDLES):
        raise RuntimeError(f"web call characters missing: {sorted(set(HANDLES) - found)}")

    for character in characters:
        character_id = character["id"]
        bundle_id = character["voice_id"]
        if bundle_id is None:
            bundle_id = bind.execute(
                sa.text("INSERT INTO character_voice (name) VALUES (:name) RETURNING id"),
                {"name": character["handle"]},
            ).scalar_one()
            bind.execute(
                sa.text("""
                    INSERT INTO character_voice_language
                        (character_voice_id, language, voice_id)
                    VALUES (:bundle_id, 'ko', :voice_id)
                """),
                {"bundle_id": bundle_id, "voice_id": UUID(DEFAULT_KOREAN_VOICE_ID)},
            )
            bind.execute(
                sa.text("UPDATE character SET voice_id = :bundle_id WHERE id = :character_id"),
                {"bundle_id": bundle_id, "character_id": character_id},
            )
        voice = bind.execute(
            sa.text("""
                SELECT voice_id FROM character_voice_language
                 WHERE character_voice_id = :bundle_id AND language = 'ko'
            """),
            {"bundle_id": bundle_id},
        ).scalar_one_or_none()
        if voice is None:
            raise RuntimeError(f"Korean voice missing for {character['handle']}")

        stages = _stages_requiring_catalog(bind, character_id)
        if not stages or stages[0][0] != 1:
            raise RuntimeError(f"first call stage missing for {character['handle']}")
        _check_catalog(base_url, _uuid(character["character_uid"]), stages, token)

    bind.execute(
        sa.text("UPDATE character SET chat_enabled = true WHERE handle IN :handles")
        .bindparams(sa.bindparam("handles", expanding=True)),
        {"handles": HANDLES},
    )
if __name__ == "__main__":
    activate()
