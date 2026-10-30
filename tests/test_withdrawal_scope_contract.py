"""탈퇴가 지우는 표와 남기는 표가 모델 FK 와 같은지 고정한다.

탈퇴는 `DELETE member` 한 문장이고 범위는 FK 가 정한다. 그래서 새 표가 회원을 가리키면
탈퇴 때 소리 없이 지워진다. 거래 기록이라면 회원 대신 거래 당사자(`party`)를 가리켜야 하고,
당사자를 가리키는 표는 파기 규칙이 있어야 기한이 지난 뒤 지워진다. 어느 쪽으로든 새 표를
분류하지 않으면 이 시험이 깨진다.
"""

import app.models  # noqa: F401 — registers all models with Base
from app.db.base import Base
from app.services.member.retention import (
    DELETED_WITH_MEMBER,
    PURGE_RULES,
    UNLINKED_FROM_MEMBER,
)


def _fks_to(table: str):
    return [
        (t.name, fk)
        for t in Base.metadata.tables.values()
        for fk in t.foreign_keys
        if fk.column.table.name == table
    ]


def _referencing(table: str) -> set[str]:
    return {name for name, _ in _fks_to(table)}


def test_tables_pointing_at_member_are_the_ones_withdrawal_deletes():
    assert _referencing("member") == DELETED_WITH_MEMBER | UNLINKED_FROM_MEMBER
    for name, fk in _fks_to("member"):
        expected = "SET NULL" if name in UNLINKED_FROM_MEMBER else "CASCADE"
        assert fk.ondelete == expected, (name, fk.parent.name)


def test_tables_pointing_at_party_have_a_purge_rule():
    assert _referencing("party") - {"member", "party_contact"} == set(PURGE_RULES)


def test_member_number_is_the_party_number():
    (fk,) = Base.metadata.tables["member"].c.id.foreign_keys
    assert fk.column.table.name == "party"
