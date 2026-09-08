"""Focused catalog-maintenance behavior checks."""

from pathlib import Path

from scripts.llmwiki_lib import _render_raw_catalog_rows


def test_catalog_renderer_preserves_korean_localization_of_english_metadata() -> None:
    raw_path = Path("llmwiki/raw/example.md")
    localized_description = "영어 metadata의 의미를 충실하게 옮긴 한글 설명이다."

    rows = _render_raw_catalog_rows(
        {
            raw_path: {
                "title": "Example evidence",
                "description": "English metadata meaning for the example evidence",
                "synthesis_status": "pending",
            }
        },
        existing_descriptions={raw_path.name: localized_description},
    )

    assert rows == [f"| [Example evidence](example.md) | {localized_description} |"]
