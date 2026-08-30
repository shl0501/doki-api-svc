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


@pytest.mark.asyncio
async def test_display_name_falls_back_to_none_when_nickname_is_blank(monkeypatch):
    """닉네임이 비어 있으면 이름을 안 보낸다.

    빈 문자열을 보내면 chat-svc 가 그것을 이름으로 받아 캐릭터가 아무도 아닌 사람을
    부르게 된다. 없으면 없다고 말해야 저쪽이 자기 기본 이름으로 떨어진다 — 가입 직후
    프로필을 아직 안 받은 회원이 여기 걸린다.
    """
    for blank in (None, "", "   "):
        async def fake_scalar(*args, **kwargs):
            return blank

        class _Session:
            async def __aenter__(self):
                return self
            async def __aexit__(self, *exc):
                return False
            scalar = staticmethod(fake_scalar)

        monkeypatch.setattr(
            "app.db.session.AsyncSessionLocal", lambda: _Session(), raising=False
        )
        assert await chat_svc._display_name_for(1) is None
