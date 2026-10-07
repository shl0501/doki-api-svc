"""모듈을 단독으로 먼저 import 해도 순환 import 가 없어야 한다.

운영 서버는 `app.main` 과 다른 순서로 모듈을 처음 읽을 수 있다. 2026-10-07 에
`content_access` 가 `app.services.character` 를 모듈 첫머리에서 import 해 배포가 두 번
실패했다(테스트는 `app.main` 순서로만 읽어 통과했다).
"""

import subprocess
import sys

import pytest


@pytest.mark.parametrize(
    "module",
    [
        "app.services.content_access",
        "app.services.character.action_category",
        "app.api.routes.characters",
        "app.api.routes.system",
        "app.server",
        "app.services.member.review_account",
        "app.api.routes.auth_review",
        "app.services.credit.commerce",
    ],
)
def test_module_imports_standalone(module):
    result = subprocess.run(
        [sys.executable, "-c", f"import {module}"],
        capture_output=True,
        text=True,
        env={"DEBUG": "true", "PATH": ""},
    )
    assert result.returncode == 0, result.stderr[-2000:]
