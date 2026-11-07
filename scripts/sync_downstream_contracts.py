"""하위 서비스 소비자 계약의 DIGEST 를 다시 쓰고, 상대 레포 복사본을 맞춘다.

정본은 `tests/contracts/downstream/<서비스>.json` 이다. 고친 뒤 이 스크립트를 돌리면 DIGEST 를
다시 쓰고, 상대 레포 체크아웃을 주면 그 레포의 복사본 자리에 계약 파일과 DIGEST 를 옮긴다.

    python scripts/sync_downstream_contracts.py \
        --chat-svc ../chat-svc --voice-svc ../voice-svc

절차는 `docs/downstream-contracts.md`.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "tests" / "contracts" / "downstream"
# 상대 레포 안의 복사본 자리. 상대 레포의 계약 테스트가 이 자리를 읽는다.
TARGETS = {
    "chat-svc": Path("tests/fixtures/api_svc_contract"),
    "voice-svc": Path("server/tests/fixtures/api-svc-contract"),
}


def _normalized(path: Path) -> bytes:
    return path.read_bytes().replace(b"\r\n", b"\n")


def write_digest() -> None:
    lines = []
    for service in sorted(TARGETS):
        name = f"{service}.json"
        data = _normalized(SOURCE / name)
        (SOURCE / name).write_bytes(data)
        lines.append(f"{hashlib.sha256(data).hexdigest()}  {name}")
    (SOURCE / "DIGEST").write_bytes(("\n".join(lines) + "\n").encode("utf-8"))


def copy_to(service: str, checkout: Path) -> None:
    target = checkout / TARGETS[service]
    target.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SOURCE / f"{service}.json", target / f"{service}.json")
    shutil.copyfile(SOURCE / "DIGEST", target / "DIGEST")
    print(f"{service}: {target}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for service in TARGETS:
        parser.add_argument(f"--{service}", type=Path, help=f"{service} 체크아웃 경로")
    args = parser.parse_args()
    write_digest()
    for service in TARGETS:
        checkout = getattr(args, service.replace("-", "_"))
        if checkout is not None:
            copy_to(service, checkout)


if __name__ == "__main__":
    main()
