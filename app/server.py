"""Production API entrypoint with bounded response transport disposal."""
import argparse

import uvicorn

from app.config import get_settings
from app.server_protocol import auto_protocol


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reload", action="store_true")
    parser.add_argument("--workers", type=int, default=None)
    args = parser.parse_args()
    settings = get_settings()
    uvicorn.run("app.main:app", host=args.host, port=args.port,
                reload=args.reload, workers=args.workers, http=auto_protocol(),
                proxy_headers=settings.server_proxy_headers,
                forwarded_allow_ips=settings.server_forwarded_allow_ips,
                timeout_keep_alive=settings.server_keep_alive_timeout_seconds,
                timeout_graceful_shutdown=settings.server_graceful_shutdown_timeout_seconds)


if __name__ == "__main__":
    main()
