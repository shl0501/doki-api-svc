"""시드 번들의 CDN 절대 URL 이 적재 환경을 따라오는지.

번들은 DB 스냅샷이라 export 한 환경의 CDN 호스트가 값에 그대로 실린다
(character_stage.opening_audio_url 이 유일한 그런 컬럼 — 나머지는 file_store.key 라
호스트가 없다). dev 번들을 prod 에 넣으면 prod 앱이 dev CDN 을 가리키게 되므로,
로더가 적재 시점에 이 환경의 CDN_BASE_URL 로 다시 씌운다.
"""

from __future__ import annotations

import json

from scripts.seed import CDN_URL_COLUMNS, DEFAULT_PATH, _rehost_cdn


NEW = "https://cdn.dev.dokilabs.com"


def test_경로를_보존하며_호스트만_바꾼다():
    got = _rehost_cdn(
        "https://d2vnjr9ky4ygi1.cloudfront.net/characters/2/openings/stage-1.mp3", NEW
    )
    assert got == f"{NEW}/characters/2/openings/stage-1.mp3"


def test_쿼리를_보존한다():
    got = _rehost_cdn("https://old.example.com/a/b.mp3?v=2", NEW)
    assert got == f"{NEW}/a/b.mp3?v=2"


def test_끝의_슬래시가_겹치지_않는다():
    got = _rehost_cdn("https://old.example.com/a.mp3", NEW + "/")
    assert got == f"{NEW}/a.mp3"


def test_이미_이_환경_호스트면_그대로다():
    url = f"{NEW}/characters/2/openings/stage-1.mp3"
    assert _rehost_cdn(url, NEW) == url


def test_CDN이_비면_손대지_않는다():
    """로컬에서 CDN 없이 띄운 경우 — 값을 망가뜨리는 것보다 원래 호스트로 남는 게 낫다."""
    url = "https://d2vnjr9ky4ygi1.cloudfront.net/a.mp3"
    assert _rehost_cdn(url, "") == url
    assert _rehost_cdn(url, "   ") == url


def test_URL이_아닌_값은_통과한다():
    assert _rehost_cdn(None, NEW) is None
    assert _rehost_cdn("", NEW) == ""
    assert _rehost_cdn("characters/2/openings/stage-1.mp3", NEW) == (
        "characters/2/openings/stage-1.mp3"
    )
    assert _rehost_cdn(7, NEW) == 7


def test_번들의_해당_컬럼이_실제로_절대URL을_담고_있다():
    """이 목록이 비어 있거나 컬럼 이름이 바뀌면 정규화가 조용히 무력해진다."""
    bundle = json.loads(DEFAULT_PATH.read_text(encoding="utf-8"))
    assert CDN_URL_COLUMNS, "정규화 대상이 비어 있다"

    for table, columns in CDN_URL_COLUMNS.items():
        spec = bundle["tables"][table]
        for column in columns:
            assert column in spec["columns"], f"{table}.{column} 이 번들에 없다"
            idx = spec["columns"].index(column)
            values = [r[idx] for r in spec["rows"] if r[idx]]
            assert values, f"{table}.{column} 에 값이 하나도 없다"
            assert all(
                v.startswith(("http://", "https://")) for v in values
            ), f"{table}.{column} 에 절대 URL 이 아닌 값이 섞여 있다"


def test_다른_미디어_URL은_번들에_호스트가_없다():
    """file_store.key 가 상대 경로라는 원칙(ADR-0007)이 지켜지는지."""
    bundle = json.loads(DEFAULT_PATH.read_text(encoding="utf-8"))
    spec = bundle["tables"]["file_store"]
    idx = spec["columns"].index("key")
    keys = [r[idx] for r in spec["rows"] if r[idx]]
    assert keys
    assert not any(k.startswith(("http://", "https://")) for k in keys)
