"""웹툰 인트로 패널의 계약 — 스키마 제약·시드 등록·API 기본값·적재 콘텐츠 정합.

앱은 패널을 순서대로 그리고 모르는 type 을 건너뛰는 렌더러다. 그 계약이 서버에서
깨지지 않도록, 콘텐츠가 DB CHECK 를 통과하는지 삽입 전에 여기서 먼저 확인한다.
"""

from app.api.schemas.character import CallStageOption
from app.models.character.character_stage_intro_panel import (
    CharacterStageIntroPanel,
    IntroPanelType,
)
from scripts.load_stage_intro_panels import PANELS, TAGLINES
from scripts.seed import SEED_TABLES


def test_panel_table_is_seeded_next_to_the_page_it_replaces() -> None:
    assert SEED_TABLES.index("character_stage_intro_panel") == (
        SEED_TABLES.index("character_stage_intro_page") + 1
    )


def test_panel_constraints_enforce_the_authoring_rules() -> None:
    names = {c.name for c in CharacterStageIntroPanel.__table__.constraints if c.name}
    assert {
        "uq_stage_intro_panel",
        "ck_stage_intro_panel_no",
        "ck_stage_intro_panel_type",
        "ck_stage_intro_panel_image_scope",
        "ck_stage_intro_panel_text_required",
    } <= names


def test_call_stage_option_defaults_keep_old_clients_untouched() -> None:
    # intro_panels 는 새 필드다 — 기본값이 비어 있어야 패널 없는 단계·구버전 응답이
    # 지금과 완전히 같은 모양으로 남는다.
    option = CallStageOption(index=1, label="1단계", kind="relationship", unlocked=True)
    assert option.intro == []
    assert option.intro_panels == []


def test_loader_content_passes_the_db_checks() -> None:
    assert PANELS and TAGLINES
    for (character_id, stage_no), panels in PANELS.items():
        assert panels, (character_id, stage_no)
        for panel_type, text, image_url in panels:
            assert panel_type in IntroPanelType.ALL
            assert (panel_type == "PHOTO") == (image_url is not None)
            assert panel_type == "PHOTO" or text
    for tagline in TAGLINES.values():
        assert 0 < len(tagline) <= 200
