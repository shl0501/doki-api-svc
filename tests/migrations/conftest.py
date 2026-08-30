from __future__ import annotations

import os
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg.rows import dict_row

from app.config import get_settings


BACKEND_ROOT = Path(__file__).parents[2]


def _admin_url() -> str:
    url = os.environ.get("MIGRATION_TEST_DATABASE_URL", "").strip()
    if not url:
        pytest.skip("MIGRATION_TEST_DATABASE_URL is required for PostgreSQL migrations")
    return url


@pytest.fixture
def migration_db(monkeypatch: pytest.MonkeyPatch):
    admin_url = _admin_url()
    database_name = f"stream_attempt_{uuid4().hex}"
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
        yield target_url
    finally:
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


def _upgrade(revision: str) -> None:
    command.upgrade(_alembic_config(), revision)


def _downgrade(revision: str) -> None:
    command.downgrade(_alembic_config(), revision)


def _rows(url: str, sql: str) -> list[dict]:
    with psycopg.connect(url, row_factory=dict_row) as connection:
        return connection.execute(sql).fetchall()
