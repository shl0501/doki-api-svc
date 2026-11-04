from app.main import app


HTTP_METHODS = {"get", "post", "put", "patch", "delete", "options", "head"}

LEGACY_METHODS_BY_PATH = {
    "/api/v1/auth/apple": {"POST"},
    "/api/v1/auth/google": {"POST"},
    "/api/v1/auth/guest": {"POST"},
    "/api/v1/auth/kakao": {"POST"},
    "/api/v1/auth/refresh": {"POST"},
    "/api/v1/calls/{call_id}/end": {"POST"},
    "/api/v1/characters": {"GET"},
    "/api/v1/characters/search": {"GET"},
    "/api/v1/characters/categories": {"GET"},
    "/api/v1/home/banners": {"GET"},
    "/api/v1/characters/{character_id}": {"GET"},
    "/api/v1/characters/{character_id}/actions": {"GET"},
    "/api/v1/characters/{character_id}/call-clips": {"GET"},
    "/api/v1/characters/{character_id}/call-videos": {"GET"},
    "/api/v1/characters/{character_id}/chapters": {"GET"},
    "/api/v1/characters/{character_id}/block": {"DELETE", "POST"},
    "/api/v1/characters/{character_id}/follow": {"DELETE", "POST"},
    "/api/v1/characters/{character_id}/followup-clip": {"POST"},
    "/api/v1/characters/{character_id}/gallery": {"GET"},
    "/api/v1/characters/{character_id}/photos": {"GET"},
    "/api/v1/characters/{character_id}/photos/{photo_id}/unlock": {"POST"},
    "/api/v1/characters/{character_id}/special-clips": {"GET"},
    "/api/v1/conversations": {"GET"},
    "/api/v1/conversations/{character_id}/calls": {"POST"},
    "/api/v1/conversations/{character_id}/messages": {"GET"},
    "/api/v1/conversations/{character_ref}/messages:stream": {"POST"},
    "/api/v1/conversations/{character_ref}/turns/{turn_id}/events": {"GET"},
    "/api/v1/credits/packages": {"GET"},
    "/api/v1/dev/ai-log": {"GET"},
    "/api/v1/dev/ai-log/page": {"GET"},
    "/api/v1/dev/chat/runs/{run_id}/events": {"GET"},
    "/api/v1/dev/chat/runs/{run_id}/messages:stream": {"POST"},
    "/api/v1/dev/clip-usage": {"GET"},
    "/api/v1/dev/clip-usage.json": {"GET"},
    "/api/v1/explore": {"GET"},
    "/api/v1/explore/{character_id}/swipe": {"POST"},
    "/api/v1/gallery/{gallery_id}/like": {"DELETE", "POST"},
    "/api/v1/me/push-token": {"DELETE", "POST"},
    "/api/v1/members/me": {"DELETE", "GET"},
    "/api/v1/members/me/consent": {"GET", "PUT"},
    "/api/v1/members/me/consent/marketing": {"PATCH"},
    "/api/v1/terms": {"GET"},
    "/api/v1/app/config": {"GET"},
    "/api/v1/members/me/credits": {"GET"},
    "/api/v1/members/me/following": {"GET"},
    "/api/v1/members/me/blocks": {"GET"},
    "/api/v1/members/me/likes/gallery": {"GET"},
    "/api/v1/members/me/likes/shorts": {"GET"},
    "/api/v1/members/me/payments": {"GET"},
    "/api/v1/reports": {"POST"},
    "/api/v1/shorts": {"GET"},
    "/api/v1/shorts/{shorts_id}/like": {"DELETE", "POST"},
    "/health": {"GET"},
    "/health3": {"GET"},
}


def _surface() -> dict[str, set[str]]:
    return {
        path: {
            method.upper()
            for method in item
            if method.lower() in HTTP_METHODS
        }
        for path, item in app.openapi()["paths"].items()
    }


def test_every_legacy_route_and_method_remains_available():
    current = _surface()
    for path, methods in LEGACY_METHODS_BY_PATH.items():
        assert path in current
        assert methods <= current[path]


def test_public_app_does_not_register_admin_character_writer_routes():
    assert not any(
        path.startswith("/api/v1/admin/characters") for path in _surface()
    )


def test_retired_non_stream_chat_turn_is_not_registered():
    """채팅 턴의 입구는 `messages:stream` 하나다. 같은 경로의 POST 는 없고 이력 GET 만 남는다."""
    current = _surface()
    assert "/api/v1/conversations/{character_ref}/messages" not in current
    assert current["/api/v1/conversations/{character_id}/messages"] == {"GET"}


def test_retired_app_trace_route_is_not_registered():
    """앱 흐름 기록 `POST /api/v1/trace` 는 없다. 호출자가 없어 라우트·스위치째 걷었다(F27 ③)."""
    assert "/api/v1/trace" not in _surface()
