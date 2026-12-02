"""마이그레이션이 언어별 문구를 넣고 뺄 때 쓰는 규칙 하나.

문구는 `{언어: 글}` 사전에 담긴다(`ui.copy` 의 각 원문, 카테고리 이름, 행동 탭 제목 등). 이 모양을
감싸는 바깥 모양은 표마다 다르지만, 넣고 빼는 규칙은 하나다.

- 넣기: 그 언어 칸이 비었을 때만 넣는다. 비었다 = 키가 없거나, None 이거나, 공백뿐인 글.
  운영자가 적은 값은 그대로 둔다(글이 아닌 값도 운영자가 적은 것으로 본다).
- 빼기: 그 칸이 우리가 넣은 글과 같을 때만 뺀다.
- 모양이 다른 항목(사전이 아닌 것)은 건드리지 않는다.
- `ui.copy` 표에서 우리가 넣어 생긴 원문 항목은, 빼서 비면 지운다.

예전 마이그레이션(142·176·185·186·191·192)은 이 규칙을 각자 다시 썼고 세부가 갈렸다(빈 값 판정
셋, 행이 없을 때 건너뛰기·멈추기 섞임). 이미 돈 이력이므로 upgrade 는 그대로 두고(191 downgrade 의
KeyError 만 고쳤다), 앞으로의 마이그레이션은 이 모듈을 쓴다.

이 모듈은 마이그레이션이 가져다 쓰므로 앱 설정·엔진·모델을 가져오지 않는다. 바꾸면 이미 돈
마이그레이션의 재실행 결과도 바뀌니, 규칙을 바꿀 때는 `tests/test_migration_copy.py` 를 같이 본다.
"""

from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa

Texts = dict[str, str]


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def fill(entry: dict, texts: Texts) -> bool:
    """`entry` 의 빈 언어 칸에 `texts` 를 넣는다. 바꿨으면 True."""
    changed = False
    for language, text in texts.items():
        if _blank(entry.get(language)):
            entry[language] = text
            changed = True
    return changed


def unfill(entry: dict, texts: Texts) -> bool:
    """`entry` 에서 우리가 넣은 글과 같은 칸만 뺀다. 바꿨으면 True."""
    changed = False
    for language, text in texts.items():
        if language in entry and entry[language] == text:
            del entry[language]
            changed = True
    return changed


def add_copy(table: dict, copy: dict[str, Texts]) -> bool:
    """`ui.copy` 모양(`{원문: {언어: 글}}`)에 문구를 넣는다. 원문이 없으면 항목을 만든다."""
    changed = False
    for source, texts in copy.items():
        entry = table.get(source)
        if entry is None:
            table[source] = dict(texts)
            changed = True
        elif isinstance(entry, dict):
            changed = fill(entry, texts) or changed
    return changed


def remove_copy(table: dict, copy: dict[str, Texts]) -> bool:
    """`add_copy` 를 되돌린다. 우리가 넣은 글만 빼고, 그래서 빈 원문 항목은 지운다."""
    changed = False
    for source, texts in copy.items():
        entry = table.get(source)
        if isinstance(entry, dict) and unfill(entry, texts):
            changed = True
            if not entry:
                del table[source]
    return changed


def load_config(conn, key: str) -> Any | None:
    """`app_config` 의 JSON 값. 행이 없으면 None — 시드가 만드는 행은 새 DB 에서 아직 없을 수 있다.

    값이 깨진 JSON 이면 멈춘다. 깨진 운영 값을 덮어쓰면 되돌릴 수 없다.
    """
    row = conn.execute(sa.text("SELECT value FROM app_config WHERE key = :key"), {"key": key}).first()
    if row is None:
        return None
    raw = row[0]
    if raw is None or not str(raw).strip():
        return {}
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise RuntimeError(f"app_config {key!r} is not valid JSON; fix it before migrating") from exc


def save_config(conn, key: str, value: Any) -> None:
    conn.execute(
        sa.text("UPDATE app_config SET value = :value WHERE key = :key"),
        {"key": key, "value": json.dumps(value, ensure_ascii=False, sort_keys=True)},
    )
