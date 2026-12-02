"""마이그레이션 시험의 임시 DB 와 alembic 호출.

alembic 명령은 부를 때마다 마이그레이션 파일 전부를 다시 읽는다(197개에 약 1.7초 — 한 단계를 올리는
일 자체보다 크다). 여기서는 읽은 `ScriptDirectory` 를 프로세스에서 한 번만 만들어 다시 쓴다.

시험 하나는 자기 마이그레이션 한 단계만 돌린다. 빈 DB 에서 시험이 처음 부르는 `_upgrade(X)` 는
체인을 처음부터 올리지 않고, 리비전 X 상태로 한 번 만들어 둔 템플릿 DB 를 복제해 받는다
(`CREATE DATABASE … TEMPLATE`). 템플릿은 이미 만든 가장 가까운 조상 템플릿에서 이어 올리므로
체인 전체는 워커마다 한 번만 돈다. 체인이 처음부터 끝까지 올라가는지는 체인 시험이 따로 본다.

템플릿은 (환경 변수, 리비전) 으로 나눈다 — 환경에 따라 다르게 도는 마이그레이션(`_is_dev` 등)이
다른 환경의 템플릿을 받지 않게. 첫 `_upgrade` 전에 DB 에 무언가를 만든 시험은 빈 DB 가 아니므로
예전처럼 그 DB 에서 직접 올린다.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
from collections import deque
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from alembic.config import Config
from alembic.runtime.environment import EnvironmentContext
from alembic.script import ScriptDirectory
from psycopg.rows import dict_row

from app.config import get_settings


BACKEND_ROOT = Path(__file__).parents[2]

#: 시험마다 바뀌어 템플릿 구분에 쓰면 안 되는 환경 변수.
_VOLATILE_ENV = frozenset({"POSTGRES_DB", "PYTEST_CURRENT_TEST"})

#: (환경 지문, 리비전) → 템플릿 DB 이름. 워커(프로세스)마다 따로 가진다.
_templates: dict[tuple[str, str], str] = {}
#: 지금 시험의 DB. migration_db 가 채운다.
_current: dict[str, str] = {}


def _admin_url() -> str:
    url = os.environ.get("MIGRATION_TEST_DATABASE_URL", "").strip()
    if not url:
        pytest.skip("MIGRATION_TEST_DATABASE_URL is required for PostgreSQL migrations")
    return url


def _admin(sql: str) -> None:
    with psycopg.connect(_current["admin_url"], autocommit=True) as connection:
        connection.execute(sql)


@pytest.fixture(scope="session", autouse=True)
def _migration_templates():
    yield
    if not _templates:
        return
    with psycopg.connect(_admin_url(), autocommit=True) as connection:
        for name in _templates.values():
            connection.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    _templates.clear()


@pytest.fixture
def migration_db(monkeypatch: pytest.MonkeyPatch):
    admin_url = _admin_url()
    database_name = f"rqc_test_api_{uuid4().hex}"
    with psycopg.connect(admin_url, autocommit=True) as connection:
        connection.execute(f'CREATE DATABASE "{database_name}"')

    try:
        connection_info = psycopg.conninfo.conninfo_to_dict(admin_url)
        monkeypatch.setenv("POSTGRES_HOST", connection_info.get("host", "localhost"))
        monkeypatch.setenv("POSTGRES_PORT", str(connection_info.get("port", 5432)))
        monkeypatch.setenv("POSTGRES_USER", connection_info.get("user", "postgres"))
        monkeypatch.setenv("POSTGRES_PASSWORD", connection_info.get("password", ""))
        monkeypatch.setenv("POSTGRES_DB", database_name)
        get_settings.cache_clear()

        target_url = psycopg.conninfo.make_conninfo(admin_url, dbname=database_name)
        _current.update(admin_url=admin_url, name=database_name, url=target_url)
        yield target_url
    finally:
        _current.clear()
        try:
            get_settings.cache_clear()
        finally:
            with psycopg.connect(admin_url, autocommit=True) as connection:
                connection.execute(
                    f'DROP DATABASE IF EXISTS "{database_name}" WITH (FORCE)'
                )


def _alembic_config() -> Config:
    config = Config(BACKEND_ROOT / "alembic.ini")
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    return config


_script_cache: list[ScriptDirectory] = []


def _script() -> ScriptDirectory:
    if not _script_cache:
        _script_cache.append(ScriptDirectory.from_config(_alembic_config()))
    return _script_cache[0]


def _run(revision: str, step) -> None:
    """alembic 의 upgrade/downgrade 명령과 같은 일을, 읽어 둔 ScriptDirectory 로 한다."""
    script = _script()
    with EnvironmentContext(
        _alembic_config(), script, fn=lambda rev, context: step(script, revision, rev),
        as_sql=False, starting_rev=None, destination_rev=revision, tag=None,
    ):
        script.run_env()


def _env_fingerprint() -> str:
    items = sorted((k, v) for k, v in os.environ.items() if k not in _VOLATILE_ENV)
    return hashlib.sha256(repr(items).encode()).hexdigest()[:16]


def _resolve(revision: str) -> str | None:
    """리비전 이름 하나로 풀리면 그 id, 아니면(base·상대 표기·여러 head) None."""
    try:
        resolved = _script().get_revision(revision)
    except Exception:
        return None
    return getattr(resolved, "revision", None)


def _is_empty() -> bool:
    with psycopg.connect(_current["url"]) as connection:
        count = connection.execute(
            "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast') "
            "AND c.relkind IN ('r', 'p', 'v', 'm', 'S')"
        ).fetchone()[0]
    return count == 0


@contextlib.contextmanager
def _pointing_at(database_name: str):
    previous = os.environ.get("POSTGRES_DB")
    os.environ["POSTGRES_DB"] = database_name
    get_settings.cache_clear()
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("POSTGRES_DB", None)
        else:
            os.environ["POSTGRES_DB"] = previous
        get_settings.cache_clear()


def _nearest_template(fingerprint: str, target: str) -> str | None:
    """target 자신부터 조상 쪽으로 가까운 순서대로 찾아, 이미 만든 템플릿을 돌려준다."""
    script = _script()
    queue, seen = deque([target]), set()
    while queue:
        revision = queue.popleft()
        if revision in seen:
            continue
        seen.add(revision)
        if (fingerprint, revision) in _templates:
            return _templates[(fingerprint, revision)]
        down = script.get_revision(revision).down_revision
        queue.extend(down if isinstance(down, tuple) else ([down] if down else []))
    return None


def _template(target: str) -> str:
    fingerprint = _env_fingerprint()
    key = (fingerprint, target)
    if key in _templates:
        return _templates[key]
    source = _nearest_template(fingerprint, target)
    name = f"rqc_tpl_api_{uuid4().hex}"
    _admin(f'CREATE DATABASE "{name}"' + (f' TEMPLATE "{source}"' if source else ""))
    try:
        with _pointing_at(name):
            _run(target, ScriptDirectory._upgrade_revs)
    except BaseException:
        _admin(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        raise
    _templates[key] = name
    return name


def _upgrade(revision: str) -> None:
    target = _resolve(revision)
    if target is not None and _current and _is_empty():
        template = _template(target)
        name = _current["name"]
        _admin(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        _admin(f'CREATE DATABASE "{name}" TEMPLATE "{template}"')
        return
    _run(revision, ScriptDirectory._upgrade_revs)


def _downgrade(revision: str) -> None:
    _run(revision, ScriptDirectory._downgrade_revs)


def _rows(url: str, sql: str) -> list[dict]:
    with psycopg.connect(url, row_factory=dict_row) as connection:
        return connection.execute(sql).fetchall()
