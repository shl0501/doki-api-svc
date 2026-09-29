"""`.env.example` 과 Settings 의 키가 어긋나지 않게 고정한다.

설정을 더하고 템플릿에 안 적으면 그 키는 배포 env 를 만드는 사람 눈에 보이지 않고,
설정을 지우고 템플릿에 남기면 아무도 읽지 않는 값을 계속 채우게 된다. 둘 다 실제로
있었다(템플릿에 없는 키 50여 개, 코드가 읽지 않는 키 4개).
"""

import re
from pathlib import Path

from app.config import Settings

ENV_EXAMPLE = Path(__file__).parents[1] / ".env.example"
# `KEY=값` 과 코드 기본값을 보여 주는 `# KEY=값` 을 모두 키로 센다.
KEY_LINE = re.compile(r"^#?\s*([A-Z][A-Z0-9_]*)=")
# Settings 가 아니라 docker compose 가 읽는 키.
COMPOSE_ONLY = {"API_PORT", "WEB_API_PORT"}


def _template_keys() -> set[str]:
    keys = set()
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        match = KEY_LINE.match(line)
        if match:
            keys.add(match.group(1))
    return keys


def test_every_setting_is_listed_in_env_example():
    settings_keys = {name.upper() for name in Settings.model_fields}
    assert sorted(settings_keys - _template_keys()) == []


def test_env_example_lists_no_key_the_code_ignores():
    settings_keys = {name.upper() for name in Settings.model_fields}
    assert sorted(_template_keys() - settings_keys - COMPOSE_ONLY) == []
