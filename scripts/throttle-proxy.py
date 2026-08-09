#!/usr/bin/env python3
"""느린 망을 흉내 내는 로컬 리버스 프록시 — 이 앱 트래픽만 느려진다.

Network Link Conditioner 는 맥 전체(브라우저·git·다른 앱)를 같이 묶는다. 이 프록시는
앱이 바라보는 주소만 갈아끼우므로 대상이 정확하다.

앱 트래픽은 두 갈래다:
  1. API      http://127.0.0.1:8000
  2. 미디어    CloudFront (URL 은 API 응답 안에 CDN_BASE_URL + key 로 조립돼 들어온다)

그래서 API 응답 JSON 안의 CDN 주소를 이 프록시 주소로 바꿔 준다. 그 결과 앱은
`API_BASE_URL` 하나만 프록시로 돌리면 영상까지 전부 이 파이프를 타게 된다 —
백엔드 .env 는 건드리지 않아도 된다.

대역폭은 전 연결이 나눠 쓰는 하나의 토큰 버킷이다. 실제 망이 그렇고, 카드 3장이
동시에 영상을 받는 캐러셀 같은 화면에서 서로 대역을 뺏는 상황이 재현돼야 한다.

실행:
  uv run python scripts/throttle-proxy.py --preset 3g
  uv run python scripts/throttle-proxy.py --preset edge --port 8090
  uv run python scripts/throttle-proxy.py --bw 500 --latency 250   # 직접 지정(kbps, ms)

앱 쪽 설정 (frontend/IOS/Config/Secrets.xcconfig):
  API_BASE_URL = http:/$()/127.0.0.1:8090

끄는 법: 프록시를 종료하고 xcconfig 를 8000 으로 되돌린 뒤 다시 빌드한다.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# Network Link Conditioner 프리셋과 같은 값. (하향 kbps, 편도 지연 ms)
PRESETS: dict[str, tuple[int, int]] = {
    "2g": (100, 600),
    "edge": (240, 400),
    "3g": (780, 100),
    "dsl": (2000, 5),
    "lte": (50_000, 25),
    "wifi": (0, 0),  # 무제한 — 프록시 경유만 하고 스로틀은 없음
}

# API 로 보낼 경로. 나머지는 전부 미디어(CDN)로 보낸다.
API_PREFIXES = ("/api/", "/docs", "/redoc", "/openapi.json", "/health", "/static/")


class TokenBucket:
    """전 연결이 공유하는 대역폭 버킷. rate=0 이면 무제한."""

    def __init__(self, rate_bytes_per_sec: float) -> None:
        self.rate = rate_bytes_per_sec
        # 버스트를 0.25초치로 제한한다. 너무 크면 첫 청크가 통째로 빠져나가
        # 느린 망 흉내가 안 난다.
        self.capacity = max(rate_bytes_per_sec * 0.25, 4096.0) if rate_bytes_per_sec else 0.0
        self.tokens = self.capacity
        self.last = time.monotonic()
        self.lock = threading.Lock()

    def consume(self, amount: int) -> None:
        if not self.rate:
            return
        remaining = float(amount)
        while remaining > 0:
            with self.lock:
                now = time.monotonic()
                self.tokens = min(self.capacity, self.tokens + (now - self.last) * self.rate)
                self.last = now
                take = min(remaining, self.tokens)
                self.tokens -= take
                remaining -= take
                if remaining <= 0:
                    return
                # 잠은 락 밖에서 잔다 — 안에서 자면 다른 연결이 굶는다.
                wait = min(0.05, remaining / self.rate)
            time.sleep(wait)


class Config:
    api_base = "http://127.0.0.1:8000"
    cdn_base = ""
    proxy_base = ""
    bucket = TokenBucket(0)
    latency = 0.0
    verbose = False


# 클라이언트가 준 헤더 중 그대로 넘기면 안 되는 것들.
_HOP_BY_HOP = {
    "host", "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade", "accept-encoding",
}
# 우리가 다시 계산하거나 의미가 달라지는 응답 헤더.
_STRIP_RESPONSE = {
    "connection", "keep-alive", "transfer-encoding", "content-encoding", "content-length",
}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "throttle-proxy"

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003
        if Config.verbose:
            sys.stderr.write("%s\n" % (fmt % args))

    def do_GET(self) -> None:
        self._proxy("GET")

    def do_HEAD(self) -> None:
        self._proxy("HEAD")

    def do_POST(self) -> None:
        self._proxy("POST")

    def do_PUT(self) -> None:
        self._proxy("PUT")

    def do_PATCH(self) -> None:
        self._proxy("PATCH")

    def do_DELETE(self) -> None:
        self._proxy("DELETE")

    def _upstream(self) -> tuple[str, bool]:
        """(업스트림 URL, API 여부)."""
        is_api = self.path.startswith(API_PREFIXES)
        base = Config.api_base if is_api else Config.cdn_base
        return base.rstrip("/") + self.path, is_api

    def _proxy(self, method: str) -> None:
        url, is_api = self._upstream()

        body = None
        length = self.headers.get("Content-Length")
        if length:
            body = self.rfile.read(int(length))

        headers = {
            k: v for k, v in self.headers.items() if k.lower() not in _HOP_BY_HOP
        }
        # gzip 을 받으면 JSON 치환이 까다로워진다. 원문으로 받는다.
        headers["Accept-Encoding"] = "identity"

        request = urllib.request.Request(url, data=body, headers=headers, method=method)

        started = time.monotonic()
        try:
            response = urllib.request.urlopen(request, timeout=30)
        except urllib.error.HTTPError as exc:
            response = exc
        except Exception as exc:  # 업스트림 연결 실패
            self.send_error(502, f"upstream error: {exc}")
            return

        # 지연은 첫 바이트 앞에 준다. 왕복 지연이라 편도의 2배.
        if Config.latency:
            time.sleep(Config.latency * 2)

        status = response.status
        out_headers = [
            (k, v) for k, v in response.headers.items() if k.lower() not in _STRIP_RESPONSE
        ]
        content_type = response.headers.get("Content-Type", "")

        # --- API 의 JSON 응답: 안에 박힌 CDN 주소를 프록시 주소로 갈아끼운다 -----
        if is_api and "json" in content_type.lower() and method != "HEAD":
            payload = response.read()
            if Config.cdn_base:
                payload = payload.replace(
                    Config.cdn_base.encode(), Config.proxy_base.encode()
                )
            self.send_response(status)
            for k, v in out_headers:
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            Config.bucket.consume(len(payload))
            self.wfile.write(payload)
            self._log(method, url, status, len(payload), started)
            return

        # --- 그 외(미디어 포함): 청크로 흘리면서 대역폭을 깎는다 ----------------
        content_length = response.headers.get("Content-Length")
        self.send_response(status)
        for k, v in out_headers:
            self.send_header(k, v)
        if content_length is not None:
            self.send_header("Content-Length", content_length)
        else:
            # 길이를 모르면 연결을 닫는 것으로 끝을 알린다.
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()

        if method == "HEAD":
            self._log(method, url, status, 0, started)
            return

        sent = 0
        chunk_size = 16 * 1024
        try:
            while True:
                chunk = response.read(chunk_size)
                if not chunk:
                    break
                Config.bucket.consume(len(chunk))
                self.wfile.write(chunk)
                sent += len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            # AVPlayer 는 필요한 구간만 받고 연결을 끊는다 — 정상이다.
            self.close_connection = True
        self._log(method, url, status, sent, started)

    def _log(self, method: str, url: str, status: int, size: int, started: float) -> None:
        if not Config.verbose:
            return
        elapsed = time.monotonic() - started
        kbps = (size * 8 / 1000 / elapsed) if elapsed > 0 and size else 0
        short = url.split("://", 1)[-1]
        if len(short) > 72:
            short = short[:34] + "…" + short[-37:]
        rng = self.headers.get("Range", "")
        sys.stderr.write(
            f"{status} {method:4s} {short:74s} {size/1024:8.1f}KB "
            f"{elapsed:6.2f}s {kbps:7.0f}kbps {rng}\n"
        )


def read_env_cdn(repo_root: Path) -> str:
    """백엔드 .env 의 CDN_BASE_URL. 미디어 URL 이 이 주소로 조립돼 내려온다."""
    env = repo_root / ".env"
    if not env.exists():
        return ""
    match = re.search(r"^CDN_BASE_URL=(.+)$", env.read_text(), re.MULTILINE)
    return match.group(1).strip() if match else ""


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--preset", choices=sorted(PRESETS), help="망 프리셋 (NLC 와 같은 값)")
    parser.add_argument("--bw", type=int, help="하향 대역폭 kbps (0=무제한). --preset 을 덮어쓴다")
    parser.add_argument("--latency", type=int, help="편도 지연 ms. --preset 을 덮어쓴다")
    parser.add_argument("--port", type=int, default=8090)
    parser.add_argument("--api", default=os.environ.get("API_UPSTREAM", "http://127.0.0.1:8000"))
    parser.add_argument("--cdn", default="", help="기본값은 backend2/.env 의 CDN_BASE_URL")
    parser.add_argument("--quiet", action="store_true", help="요청 로그 끄기")
    args = parser.parse_args()

    if args.preset:
        bw, latency = PRESETS[args.preset]
    else:
        bw, latency = 0, 0
    if args.bw is not None:
        bw = args.bw
    if args.latency is not None:
        latency = args.latency
    if not args.preset and args.bw is None:
        parser.error("--preset 또는 --bw 중 하나는 필요하다")

    cdn = args.cdn or read_env_cdn(repo_root)
    if not cdn:
        sys.stderr.write(
            "throttle-proxy: CDN_BASE_URL 을 찾지 못했다. --cdn 으로 지정하면 "
            "미디어도 이 프록시를 타게 된다.\n"
        )

    Config.api_base = args.api
    Config.cdn_base = cdn.rstrip("/")
    Config.proxy_base = f"http://127.0.0.1:{args.port}"
    Config.bucket = TokenBucket(bw * 1000 / 8)  # kbps → bytes/s
    Config.latency = latency / 1000
    Config.verbose = not args.quiet

    label = args.preset or f"{bw}kbps/{latency}ms"
    print(f"throttle-proxy: http://127.0.0.1:{args.port}  [{label}]")
    print(f"  API    → {Config.api_base}")
    print(f"  미디어  → {Config.cdn_base or '(미설정)'}")
    print(f"  대역폭  {bw or '무제한'} kbps (전 연결 공유) / 왕복 지연 {latency * 2} ms")
    print()
    print("  앱 설정: Secrets.xcconfig 의 API_BASE_URL 을 아래로 바꾸고 다시 빌드")
    print(f"    API_BASE_URL = http:/$()/127.0.0.1:{args.port}")
    print()

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.daemon_threads = True
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nthrottle-proxy: 종료")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
