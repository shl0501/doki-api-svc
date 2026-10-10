"""일부러 내린 캐릭터(유이·정다은)를 `character.hidden_ids` 에 더한다 — 웹에서도 감추려고.

2026-10-10 부터 웹 목록·탐색·검색은 `is_active` 를 보지 않는다(등록만 하고 아직 켜지 않은
새 캐릭터를 웹에 띄우려고). 그러면 113 에서 사용자가 일부러 내린 유이·정다은도 웹에
나온다. 사용자는 이 둘을 웹에서도 감추라고 했다. 웹과 앱이 함께 쓰는 감춤 목록
`character.hidden_ids` 에 둘의 id 를 더한다.

- 앱: 둘은 이미 `is_active` false 라 나오지 않았다. 달라지는 것이 없다.
- 웹: 둘이 목록·탐색·검색에서 빠진다. 프로필 상세는 원래처럼 막지 않는다.
- 이미 있는 값(예: 운영의 `1`)은 그대로 두고 더하기만 한다. 순서는 id 오름차순으로 맞춘다.
- id 는 환경마다 다를 수 있어 handle 로 찾는다. 없는 handle 은 건너뛴다.

되돌리기: 이 리비전이 더한 id 만 뺀다. 그 사이 운영자가 같은 id 를 직접 넣었어도 함께
빠지므로, 되돌린 뒤 운영 설정 화면에서 값을 확인한다.

Revision ID: 135_hide_retired_on_web
Revises: 134_profile_card_tags
Create Date: 2026-10-10
"""

from alembic import op
import sqlalchemy as sa


revision = "135_hide_retired_on_web"
down_revision = "134_profile_card_tags"
branch_labels = None
depends_on = None


KEY = "character.hidden_ids"
HANDLES = ("yui", "daeun")


def _ids(raw: str) -> set[int]:
    return {int(part) for part in raw.split(",") if part.strip()}


def _retired_ids(bind) -> set[int]:
    return set(
        bind.execute(
            sa.text("SELECT id FROM character WHERE handle IN :handles").bindparams(
                sa.bindparam("handles", expanding=True)
            ),
            {"handles": list(HANDLES)},
        ).scalars()
    )


def _write(bind, values: set[int]) -> None:
    bind.execute(
        sa.text("UPDATE app_config SET value = :value WHERE key = :key"),
        {"key": KEY, "value": ",".join(str(v) for v in sorted(values))},
    )


def upgrade() -> None:
    bind = op.get_bind()
    raw = bind.execute(
        sa.text("SELECT value FROM app_config WHERE key = :key"), {"key": KEY}
    ).scalar()
    if raw is None:
        # 099 가 넣는 행이다. 없으면 코드가 먼저 실패하므로 여기서 지어내지 않는다.
        return
    retired = _retired_ids(bind)
    if retired:
        _write(bind, _ids(raw) | retired)


def downgrade() -> None:
    bind = op.get_bind()
    raw = bind.execute(
        sa.text("SELECT value FROM app_config WHERE key = :key"), {"key": KEY}
    ).scalar()
    if raw is None:
        return
    retired = _retired_ids(bind)
    if retired:
        _write(bind, _ids(raw) - retired)
