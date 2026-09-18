from app.web_main import create_web_app


def _paths() -> set[str]:
    return set(create_web_app().openapi()["paths"])


def test_web_api_exposes_only_browser_specific_surface():
    paths = _paths()

    assert "/health" in paths
    assert "/api/v1/auth/google" in paths
    assert "/api/v1/auth/kakao/code" in paths
    assert "/api/v1/identity/verify" in paths
    assert "/api/v1/payments/prepare" in paths
    assert "/api/v1/payments/portone/webhook" in paths

    assert "/api/v1/explore" not in paths
    assert "/api/v1/conversations" not in paths
    assert "/api/v1/internal/chat/turns/{turn_id}/events" not in paths


def test_web_api_does_not_install_app_workers():
    app = create_web_app()

    assert not hasattr(app.state, "call_finalization_worker")
    assert not hasattr(app.state, "chat_stream_upstream")
