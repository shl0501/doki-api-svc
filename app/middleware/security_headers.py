from starlette.datastructures import MutableHeaders

from app.config import get_settings


class SecurityHeadersMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_response(message):
            if message["type"] == "http.response.start":
                settings = get_settings()
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
                headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
                headers.setdefault("Cache-Control", "no-store")
                if not settings.debug:
                    hsts = f"max-age={settings.hsts_max_age_seconds}"
                    if settings.hsts_include_subdomains:
                        hsts += "; includeSubDomains"
                    headers["Strict-Transport-Security"] = hsts
            await send(message)

        await self.app(scope, receive, send_response)
