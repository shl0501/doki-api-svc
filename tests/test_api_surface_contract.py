from app.main import app


HTTP_METHODS = {"get", "post", "put", "patch", "delete", "options", "head"}

LEGACY_METHODS_BY_PATH = {
    "/api/v1/admin/characters": {"GET", "POST"},
    "/api/v1/admin/characters/{character_id}": {"PATCH"},
    "/api/v1/admin/characters/{character_id}/chapters/sync": {"POST"},
    "/api/v1/admin/characters/{character_id}/actions": {"GET", "POST"},
    "/api/v1/admin/characters/{character_id}/actions/{asset_id}": {"DELETE"},
    "/api/v1/admin/characters/{character_id}/clips": {"GET", "POST"},
    "/api/v1/admin/characters/{character_id}/clips/{clip_key}": {"DELETE"},
    "/api/v1/admin/characters/{character_id}/clips/{clip_key}/reverse": {"POST"},
    "/api/v1/admin/characters/{character_id}/gallery": {"POST"},
    "/api/v1/admin/characters/{character_id}/gallery/{gallery_id}": {"DELETE"},
    "/api/v1/admin/characters/{character_id}/media": {"GET", "POST"},
    "/api/v1/admin/characters/{character_id}/media/{asset_id}": {"DELETE", "PATCH"},
    "/api/v1/admin/characters/{character_id}/photos": {"GET", "POST"},
    "/api/v1/admin/characters/{character_id}/photos/{photo_key}": {"DELETE"},
    "/api/v1/admin/characters/{character_id}/shorts": {"POST"},
    "/api/v1/admin/db/schema": {"GET"},
    "/api/v1/admin/db/tables": {"GET"},
    "/api/v1/admin/db/tables/{name}": {"GET"},
    "/api/v1/admin/login": {"POST"},
    "/api/v1/admin/media/{media_id}/original": {"POST"},
    "/api/v1/admin/media/{media_id}/thumbnail": {"POST"},
    "/api/v1/admin/media/{media_id}/variant": {"POST"},
    "/api/v1/auth/apple": {"POST"},
    "/api/v1/auth/google": {"POST"},
    "/api/v1/auth/guest": {"POST"},
    "/api/v1/auth/kakao": {"POST"},
    "/api/v1/auth/refresh": {"POST"},
    "/api/v1/calls/{call_id}/end": {"POST"},
    "/api/v1/characters": {"GET"},
    "/api/v1/characters/search": {"GET"},
    "/api/v1/characters/{character_id}": {"GET"},
    "/api/v1/characters/{character_id}/actions": {"GET"},
    "/api/v1/characters/{character_id}/call-clips": {"GET"},
    "/api/v1/characters/{character_id}/call-videos": {"GET"},
    "/api/v1/characters/{character_id}/chapters": {"GET"},
    "/api/v1/characters/{character_id}/follow": {"DELETE", "POST"},
    "/api/v1/characters/{character_id}/followup-clip": {"POST"},
    "/api/v1/characters/{character_id}/gallery": {"GET"},
    "/api/v1/characters/{character_id}/photos": {"GET"},
    "/api/v1/characters/{character_id}/photos/{photo_id}/unlock": {"POST"},
    "/api/v1/characters/{character_id}/special-clips": {"GET"},
    "/api/v1/conversations": {"GET"},
    "/api/v1/conversations/{character_id}/calls": {"POST"},
    "/api/v1/conversations/{character_id}/messages": {"GET"},
    "/api/v1/conversations/{character_ref}/messages": {"POST"},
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
    "/api/v1/members/me/credits": {"GET"},
    "/api/v1/members/me/following": {"GET"},
    "/api/v1/members/me/likes/gallery": {"GET"},
    "/api/v1/members/me/likes/shorts": {"GET"},
    "/api/v1/members/me/payments": {"GET"},
    "/api/v1/shorts": {"GET"},
    "/api/v1/shorts/{shorts_id}/like": {"DELETE", "POST"},
    "/api/v1/trace": {"POST"},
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
