"""하위 서비스 소비자 계약 파일 자체를 검사한다 (ADR-0035 X3).

`tests/contracts/downstream/<서비스>.json` 이 정본이다. 상대 레포(chat-svc·voice-svc)는 같은
파일의 복사본을 자기 앱에 대조하고, `DIGEST` 로 복사본이 정본과 같은지 본다. 계약을 고치면
`DIGEST` 를 다시 쓰고 상대 레포 복사본도 같은 내용으로 바꾼다(`docs/downstream-contracts.md`).
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent / "downstream"
SERVICES = ("chat-svc", "voice-svc")
METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}
KINDS = {"json", "sse", "bytes"}
READ_PATH = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\[\])?(\.[A-Za-z_][A-Za-z0-9_]*(\[\])?)*\??$")
PATH_TEMPLATE = re.compile(r"^(/[A-Za-z0-9._:\-]+|/\{[A-Za-z]+\}|/[A-Za-z0-9._\-]+:[A-Za-z]+)+$")


def _raw(name: str) -> bytes:
    # 체크아웃이 CRLF 로 바꿔도 같은 해시가 나오게 LF 로 접는다.
    return (HERE / name).read_bytes().replace(b"\r\n", b"\n")


def _load(service: str) -> dict:
    return json.loads(_raw(f"{service}.json"))


def _digest_lines() -> dict[str, str]:
    lines = _raw("DIGEST").decode("utf-8").splitlines()
    return {name: digest for digest, name in (line.split("  ", 1) for line in lines if line)}


def test_digest_lists_every_contract_and_matches_its_bytes() -> None:
    recorded = _digest_lines()
    assert set(recorded) == {f"{service}.json" for service in SERVICES}
    for name, digest in recorded.items():
        assert hashlib.sha256(_raw(name)).hexdigest() == digest, (
            f"{name} 이 바뀌었는데 DIGEST 를 다시 쓰지 않았다 — 상대 레포 복사본도 함께 바꾼다"
        )


@pytest.mark.parametrize("service", SERVICES)
def test_contract_shape(service: str) -> None:
    doc = _load(service)
    assert doc["consumer"] == "api-svc"
    assert doc["provider"] == service
    assert doc["version"] == 1
    ids = [endpoint["id"] for endpoint in doc["endpoints"]]
    assert len(ids) == len(set(ids)), "엔드포인트 id 는 유일하다"
    routes = [(endpoint["method"], endpoint["path"]) for endpoint in doc["endpoints"]]
    assert len(routes) == len(set(routes)), "같은 메서드·경로를 두 번 적지 않는다"
    for endpoint in doc["endpoints"]:
        label = endpoint["id"]
        assert endpoint["method"] in METHODS, label
        assert PATH_TEMPLATE.match(endpoint["path"]), label
        assert endpoint["kind"] in KINDS, label
        assert endpoint["statuses"] and all(100 <= s < 600 for s in endpoint["statuses"]), label
        assert endpoint["callers"], f"{label}: 부르는 api-svc 자리를 적는다"
        if endpoint["method"] == "GET":
            assert endpoint["request"] is None, f"{label}: GET 은 본문이 없다"
        else:
            assert isinstance(endpoint["request"], dict), f"{label}: 보내는 본문 예가 있다"
        if endpoint["query"] is not None:
            assert all(isinstance(v, str) for v in endpoint["query"].values()), label
        assert all(READ_PATH.match(path) for path in endpoint["reads"]), label
        if endpoint["kind"] == "json":
            assert isinstance(endpoint["response"], dict), f"{label}: 응답 예가 있다"
            for path in endpoint["reads"]:
                if not path.endswith("?"):
                    assert _present(endpoint["response"], path), f"{label}: 응답 예에 {path} 가 없다"
        if endpoint["kind"] == "sse":
            assert endpoint["events"] and all(endpoint["events"].values()), label


def _present(value: object, path: str) -> bool:
    """읽는 칸이 값에 있는가. 도중에 null 을 만나면 거기서 멈춘다(그 아래는 null 일 때 없다)."""
    parts = path.rstrip("?").split(".")
    return _walk(value, parts)


def _walk(value: object, parts: list[str]) -> bool:
    if not parts:
        return True
    if value is None:
        return True
    head, rest = parts[0], parts[1:]
    is_list = head.endswith("[]")
    key = head[:-2] if is_list else head
    if not isinstance(value, dict) or key not in value:
        return False
    child = value[key]
    if not is_list:
        return _walk(child, rest)
    if child is None:
        return True
    if not isinstance(child, list):
        return False
    return all(_walk(item, rest) for item in child)
