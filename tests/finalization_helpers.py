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
