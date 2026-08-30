import pytest

from app.services.character import chat_svc


async def _noop_settle(member_id, character_id):
    return None


@pytest.mark.asyncio
async def test_ensure_run_takes_slug_as_third_positional(monkeypatch):
    """세 번째 위치 인자는 슬러그다.

    여기 `stage` 가 끼어 있던 동안 오프닝 경로가 슬러그를 그 자리에 넘겼고,
    `slug` 는 None 으로 남아 run 을 못 열었다 — 첫 인사가 매번 502 였다.
    시그니처가 조용히 삼키는 자리라 타입도 로그도 잡아 주지 못했다.
    """
    seen: dict[str, object] = {}

    async def fake_open_run(member_id, character_id, slug, *, prefix):
        seen["slug"] = slug
        return "run-1"

    monkeypatch.setattr(chat_svc, "_settle_pending", _noop_settle)
    monkeypatch.setattr(chat_svc, "_open_run", fake_open_run)

    assert await chat_svc.ensure_run(1, 2, "seo-jian") == "run-1"
    assert seen["slug"] == "seo-jian"
