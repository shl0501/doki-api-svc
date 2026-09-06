"""053 — 저장된 오프닝 오디오 URL 호스트를 환경 CDN 으로 맞추는 마이그레이션.

스키마를 안 바꾸고 값만 만지므로, 체인 위치와 SQL 의 조건(어느 행을 만지고 어느 행은
두는지)만 본다. DB 실행은 CD 의 migrate 잡이 한다.
"""

from __future__ import annotations

import re
from pathlib import Path
from runpy import run_path

ROOT = Path(__file__).parents[2]
MODULE = run_path(str(ROOT / "alembic/versions/053_opening_audio_cdn_rehost.py"))
NEW = "https://cdn.dev.dokilabs.com"


def test_체인은_052_character_chapter_mode_뒤다():
    assert MODULE["revision"] == "053_opening_audio_cdn_rehost"
    assert MODULE["down_revision"] == "052_character_chapter_mode"


def test_CDN이_비면_아무것도_안_한다():
    assert MODULE["rehost_statement"]("") is None
    assert MODULE["rehost_statement"]("   ") is None


def test_호스트_패턴은_스킴과_호스트만_잡는다():
    """경로·쿼리는 남아야 한다 — 키 규약은 안 바뀌었다."""
    pattern = MODULE["_HOST_PATTERN"]
    url = "https://d2vnjr9ky4ygi1.cloudfront.net/characters/2/openings/stage-1.mp3?v=2"
    assert re.sub(pattern, NEW, url) == f"{NEW}/characters/2/openings/stage-1.mp3?v=2"


def test_UPDATE는_절대URL만_그리고_이미_이_호스트인_행은_건너뛴다():
    stmt = MODULE["rehost_statement"](NEW + "/")  # 끝 슬래시는 벗겨야 // 가 안 생긴다
    params = stmt.compile().params
    assert params["base"] == NEW
    assert params["pattern"] == MODULE["_HOST_PATTERN"]
    own = params["own"]
    assert re.match(own, f"{NEW}/characters/2/openings/stage-1.mp3")
    assert re.match(own, NEW)
    # 접두어만 같은 다른 호스트는 "이 환경"이 아니다
    assert not re.match(own, "https://cdn.dev.dokilabs.com.evil/x.mp3")
    assert not re.match(own, "https://d2vnjr9ky4ygi1.cloudfront.net/x.mp3")
    sql = str(stmt)
    assert "UPDATE character_stage" in sql
    assert "regexp_replace(opening_audio_url" in sql
