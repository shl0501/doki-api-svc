"""Remote identity doubles for relay/HTTP tests which already stub run admission."""

from uuid import UUID

from app.services.conversation.finalization_types import RunIdentity


def stub_run_identity(monkeypatch):
    async def resolve(member_id, character_id, run_id):
        return RunIdentity(
            run_id,
            member_id,
            character_id,
            UUID("11111111-1111-4111-8111-111111111111"),
            None,
        )

    monkeypatch.setattr("app.services.character.chat_svc.resolve_run_identity", resolve)


def stub_registered_run_reads(monkeypatch, session_factory):
    """Finite remote snapshots for tests which replace the finalize transport."""
    from sqlalchemy import select
    from app.models import Character, CharacterStage, ChatRunFinalization
    async def read(member_id, run_id, **kwargs):
        async with session_factory() as db:
            run = await db.get(ChatRunFinalization, run_id)
            if run is None or run.member_id != member_id:
                return None
            character = await db.get(Character, run.character_id)
            stage = await db.scalar(select(CharacterStage).where(CharacterStage.stage_uid == run.stage_uid))
            limit = stage.turn_limit if stage else 10
            return {"runId": run_id, "characterUid": str(character.character_uid),
                    "chapterUid": str(run.stage_uid), "chapter": {"status": "ACTIVE", "turnLimit": limit},
                    "turn": {"used": 0, "remaining": limit}}
    monkeypatch.setattr("app.services.character.chat_svc._run_body", read)
