"""발송기의 계약.

키가 없는 환경(로컬·CI)에서 아무것도 깨지지 않는 것이 제일 중요하다 —
푸시는 부가 기능이라, 설정이 없다고 호출부가 죽으면 안 된다.
"""

from app.services.member import push_send, push_token


async def test_disabled_without_credentials(db, monkeypatch):
    """키 파일이 없으면 조용히 0을 돌려준다."""
    monkeypatch.setattr(push_send, "_credentials", lambda: None)
    sent = await push_send.send_to_tokens(None, ["tok-a"], title="T", body="B")
    assert sent == 0


async def test_send_to_member_without_devices_skips(db, monkeypatch):
    """등록된 기기가 없으면 자격증명을 들여다보지도 않는다."""
    called = False

    def _boom():
        nonlocal called
        called = True
        return None

    monkeypatch.setattr(push_send, "_credentials", _boom)
    assert await push_send.send_to_member(db, 999, title="T", body="B") == 0
    assert called is False


def test_build_message_stringifies_data():
    """FCM data 는 값이 전부 문자열이어야 한다 — 숫자를 그대로 넣으면 400 이다."""
    msg = push_send._build_message("tok", title="T", body="B", data={"count": 3})
    assert msg["message"]["data"] == {"count": "3"}
    assert msg["message"]["apns"]["payload"]["aps"]["sound"] == "default"


async def test_dead_tokens_are_pruned(db, monkeypatch):
    """FCM 이 404 로 답한 토큰은 그 자리에서 지운다."""
    from app.models.member.member import Member

    m = Member(email="push@b.com", nickname="push", status="active")
    db.add(m)
    await db.commit()
    await db.refresh(m)
    await push_token.register(db, member_id=m.id, token="tok-dead", device_type="ios")

    class _Resp:
        status_code = 404
        text = "UNREGISTERED"

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, *a, **kw):
            return _Resp()

    monkeypatch.setattr(push_send, "_credentials", lambda: (object(), "proj"))
    monkeypatch.setattr(push_send, "_access_token", lambda creds: _noop())
    monkeypatch.setattr(push_send.httpx, "AsyncClient", lambda **kw: _Client())

    assert await push_send.send_to_member(db, m.id, title="T", body="B") == 0
    assert await push_token.tokens_for(db, m.id) == []


async def _noop() -> str:
    return "fake-access-token"
