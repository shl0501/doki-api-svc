"""통화 이어하기 계약(2026-09-22).

2026-08-31 결정이 금지했던 이어하기 스냅숏 컬럼·런타임 파일은 여전히 없다 — 이어하기는
`call_finalization_intent.run_id` 바인딩과 chat-svc run 전사만으로 동작한다. 공개 계약은
`resumed`·`session`·`active_call` 세 필드와 `/leave`·`GET /calls/{id}` 두 경로다.
설계: docs/superpowers/specs/2026-09-22-resumable-call-design.md
"""

from pathlib import Path

from app.api.schemas.chat_stream import ChatStreamRequest, OpeningStreamRequest
from app.api.schemas.conversation import (
    CallDetailResponse,
    CallResponse,
    ConversationRow,
)
from app.main import app
from app.models.chatting.video_chatting import VideoChatting

ROOT = Path(__file__).parents[1]


def test_public_call_contract_exposes_resume_fields():
    assert "resumed" in CallResponse.model_fields
    assert CallResponse.model_fields["resumed"].default is False
    assert "session" in CallDetailResponse.model_fields
    assert "resumed" not in CallDetailResponse.model_fields
    assert "active_call" in ConversationRow.model_fields
    # chat-svc run_id 와 call_id 는 스트리밍 요청에 실리지 않는다 — 통화의 정본은 서버다.
    assert "call_id" not in ChatStreamRequest.model_fields
    assert "call_id" not in OpeningStreamRequest.model_fields


def test_resume_routes_are_registered():
    paths = app.openapi()["paths"]
    assert "post" in paths["/api/v1/calls/{call_id}/leave"]
    assert "get" in paths["/api/v1/calls/{call_id}"]
    assert "post" in paths["/api/v1/calls/{call_id}/abandon"]


def test_persistence_has_no_resume_snapshot_columns():
    for column in (
        "chat_svc_run_id",
        "settlement_stage",
        "result_video_url",
        "final_dialogue",
        "reason_codes",
    ):
        assert column not in VideoChatting.__table__.c


def test_resume_only_backend_files_are_still_absent():
    assert not (ROOT / "alembic/versions/043_resumable_video_call.py").exists()
    assert not (ROOT / "app/services/conversation/call_runtime.py").exists()
