from pathlib import Path

from app.api.schemas import conversation as conversation_schemas
from app.api.schemas.chat_stream import ChatStreamRequest, OpeningStreamRequest
from app.api.schemas.conversation import CallResponse, ConversationRow
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.video_chatting import VideoChatting


ROOT = Path(__file__).parents[1]


def test_public_call_contract_has_no_resume_projection():
    assert not hasattr(conversation_schemas, "CallStartResponse")
    assert "resumed" not in CallResponse.model_fields
    assert "session" not in CallResponse.model_fields
    assert "active_call" not in ConversationRow.model_fields
    assert "call_id" not in ChatStreamRequest.model_fields
    assert "call_id" not in OpeningStreamRequest.model_fields


def test_persistence_has_no_resume_binding_or_snapshot():
    for column in (
        "chat_svc_run_id",
        "settlement_stage",
        "result_video_url",
        "final_dialogue",
        "reason_codes",
    ):
        assert column not in VideoChatting.__table__.c
    assert ChatStreamTurn.__table__.c.video_chatting_id.nullable
    assert {fk.target_fullname for fk in ChatStreamTurn.__table__.c.video_chatting_id.foreign_keys} == {"video_chatting.id"}


def test_resume_only_backend_files_are_absent():
    assert not (ROOT / "alembic/versions/043_resumable_video_call.py").exists()
    assert not (ROOT / "app/services/conversation/call_runtime.py").exists()
