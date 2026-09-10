from pathlib import Path

from app.services.character_chat.persona.drift import compute_drift
from app.services.character_chat.persona.renderer import PERSONA_SECTION, render
from app.services.character_chat.persona.spec import PersonaSpec

DATA_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "characters"


def _load_spec() -> PersonaSpec:
    return PersonaSpec.model_validate_json(
        (DATA_DIR / "vivian.persona.json").read_text(encoding="utf-8")
    )


def test_vivian_persona_spec_loads():
    spec = _load_spec()
    assert spec.identity.name == "비비안 로웬"
    assert len(spec.exemplar_bank) > 0
    assert len(spec.behavioral_policy) > 0


def test_render_with_general_tag_produces_persona_section():
    spec = _load_spec()
    drift = compute_drift((), spec.voice_spec)
    rendered = render(
        spec=spec,
        situation_tags=("general",),
        relationship_band="early",
        drift_level=drift,
        exemplar_rotation=0,
        user_message="안녕",
        skill=None,
    )
    names = [s.name for s in rendered.sections]
    assert PERSONA_SECTION in names
    persona = next(s for s in rendered.sections if s.name == PERSONA_SECTION)
    assert "비비안" in persona.content
