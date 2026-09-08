import json
from pathlib import Path

from app.services.character_chat.character import CharacterCard
from app.services.character_chat.persona.drift import compute_drift
from app.services.character_chat.persona.spec import PersonaSpec
from app.services.character_chat.persona.renderer import render
from app.services.character_chat.prompt import PromptBuilder, PromptContextTurn

DATA_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "characters"


def test_prompt_window_with_rendered_persona():
    payload = json.loads((DATA_DIR / "vivian.card.minimal.json").read_text(encoding="utf-8"))
    payload.pop("version")
    card = CharacterCard(**payload)
    spec = PersonaSpec.model_validate_json(
        (DATA_DIR / "vivian.persona.json").read_text(encoding="utf-8")
    )
    turns = [
        PromptContextTurn(role="user", content="오늘 뭐 했어?"),
        PromptContextTurn(role="assistant", content="수업 듣고 왔지."),
    ]
    rendered = render(
        spec=spec,
        situation_tags=("general",),
        relationship_band="early",
        drift_level=compute_drift(("수업 듣고 왔지.",), spec.voice_spec),
        exemplar_rotation=len(turns),
        user_message="심심해",
        skill=None,
    )
    window = PromptBuilder().build_prompt_window(
        character_card=card,
        user_message="심심해",
        recent_turns=turns,
        long_term_memories=[],
        compressed_context=None,
        rendered_persona=rendered,
        world_context=None,
    )
    messages = window.to_chat_messages(system_separator="\n")
    # 시스템 프롬프트에 렌더된 페르소나가 실리고, 마지막은 유저 메시지
    assert messages[0]["role"] == "system"
    assert "비비안" in messages[0]["content"]
    assert messages[-1] == {"role": "user", "content": "심심해"}
    # 컨텍스트 턴이 순서대로 실림
    roles = [m["role"] for m in messages]
    assert roles[-3:] == ["user", "assistant", "user"]
