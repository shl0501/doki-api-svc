"""Production API entrypoint with bounded response transport disposal."""
import argparse

import uvicorn

from app.server_protocol import auto_protocol


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reload", action="store_true")
    parser.add_argument("--workers", type=int, default=None)
    args = parser.parse_args()
    uvicorn.run("app.main:app", host=args.host, port=args.port,
                reload=args.reload, workers=args.workers, http=auto_protocol())


if __name__ == "__main__":
    main()
