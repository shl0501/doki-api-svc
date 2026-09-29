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

    _install_fcm(monkeypatch, {"tok-dead": _error(404, "UNREGISTERED")})

    assert await push_send.send_to_member(db, m.id, title="T", body="B") == 0
    assert await push_token.tokens_for(db, m.id) == []


async def _noop() -> str:
    return "fake-access-token"


class _Resp:
    def __init__(self, status_code: int, body: dict | None):
        self.status_code = status_code
        self._body = body
        self.text = ""

    def json(self):
        if self._body is None:
            raise ValueError("not json")
        return self._body


def _ok() -> _Resp:
    return _Resp(200, {"name": "projects/proj/messages/1"})


def _error(status_code: int, code: str) -> _Resp:
    """FCM v1 오류 응답의 모양."""
    return _Resp(
        status_code,
        {
            "error": {
                "code": status_code,
                "status": "INVALID_ARGUMENT" if status_code == 400 else "NOT_FOUND",
                "details": [
                    {
                        "@type": "type.googleapis.com/google.firebase.fcm.v1.FcmError",
                        "errorCode": code,
                    }
                ],
            }
        },
    )


def _install_fcm(monkeypatch, responses: dict[str, _Resp]) -> None:
    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, *, headers, json):
            return responses[json["message"]["token"]]

    monkeypatch.setattr(push_send, "_credentials", lambda: (object(), "proj"))
    monkeypatch.setattr(push_send, "_access_token", lambda creds: _noop())
    monkeypatch.setattr(push_send.httpx, "AsyncClient", lambda **kw: _Client())


async def _member_with_tokens(db, *tokens: str) -> int:
    from app.models.member.member import Member

    member = Member(email="push2@b.com", nickname="push2", status="active")
    db.add(member)
    await db.commit()
    await db.refresh(member)
    for token in tokens:
        await push_token.register(db, member_id=member.id, token=token, device_type="ios")
    return member.id


async def test_bad_message_does_not_wipe_every_device(db, monkeypatch):
    """400 은 우리가 보낸 메시지가 틀렸을 때도 나온다. 그때 토큰을 지우면 안 된다."""
    member_id = await _member_with_tokens(db, "tok-a", "tok-b")
    _install_fcm(
        monkeypatch,
        {
            "tok-a": _error(400, "INVALID_ARGUMENT"),
            "tok-b": _error(400, "INVALID_ARGUMENT"),
        },
    )

    assert await push_send.send_to_member(db, member_id, title="T", body="B") == 0
    assert sorted(await push_token.tokens_for(db, member_id)) == ["tok-a", "tok-b"]


async def test_malformed_token_is_pruned_when_the_message_reached_another_device(
    db, monkeypatch
):
    """같은 메시지가 다른 기기에 접수됐다면 메시지는 멀쩡하고 그 토큰이 틀린 것이다."""
    member_id = await _member_with_tokens(db, "tok-good", "tok-bad")
    _install_fcm(
        monkeypatch,
        {"tok-good": _ok(), "tok-bad": _error(400, "INVALID_ARGUMENT")},
    )

    assert await push_send.send_to_member(db, member_id, title="T", body="B") == 1
    assert await push_token.tokens_for(db, member_id) == ["tok-good"]


async def test_token_of_another_sender_is_pruned(db, monkeypatch):
    member_id = await _member_with_tokens(db, "tok-foreign")
    _install_fcm(monkeypatch, {"tok-foreign": _error(403, "SENDER_ID_MISMATCH")})

    assert await push_send.send_to_member(db, member_id, title="T", body="B") == 0
    assert await push_token.tokens_for(db, member_id) == []


async def test_quota_and_server_errors_keep_the_token(db, monkeypatch):
    member_id = await _member_with_tokens(db, "tok-a", "tok-b", "tok-c")
    _install_fcm(
        monkeypatch,
        {
            "tok-a": _error(429, "QUOTA_EXCEEDED"),
            "tok-b": _error(503, "UNAVAILABLE"),
            "tok-c": _Resp(403, None),
        },
    )

    assert await push_send.send_to_member(db, member_id, title="T", body="B") == 0
    assert sorted(await push_token.tokens_for(db, member_id)) == ["tok-a", "tok-b", "tok-c"]
