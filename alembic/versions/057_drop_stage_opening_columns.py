"""첫 마디(turn 0)의 옛 자리를 지운다 — `character_stage` 의 opening 컬럼 3개.

첫 마디의 정본은 chat-svc 챕터 콘텐츠 `chapterDefinition.opening{text,audioRef}` 로
옮겨졌다(2026-09-05). 문장과 소리 모두 `opening:stream` 의 `output_ready`
(`segments`·`audioRef`→`audioUrl`)로 나가고, 카탈로그 응답 `stages[].opening/opening_audio`
는 어떤 클라이언트도 읽지 않는다(웹은 미선언, iOS 는 CodingKeys 에서 제외).

그래서 `opening_line`(045)·`opening_audio_url`·`opening_audio_line`(046) 은 아무도 읽지
않는 두 번째 사본이었다. `opening_audio_url` 은 조립된 절대 CDN URL 을 담는 유일한
컬럼이라 환경별 재호스팅 장치(053, `scripts/seed.py` 의 CDN_URL_COLUMNS)까지 이 컬럼
하나를 위해 존재했다 — 컬럼과 함께 은퇴한다. 053 은 이력이라 그대로 두고, 새 DB 에서는
053 이 먼저 돌고 여기서 지운다.

downgrade 는 컬럼을 되살리되 값은 돌려주지 못한다 — 옛 값이 필요하면 chat-svc 콘텐츠의
`opening.text` 와 `audioRef`(미디어 키)에서 다시 만든다.

Revision ID: 057_drop_stage_opening_columns
Revises: 056_chapter_contract_relax
Create Date: 2026-09-07
"""

import sqlalchemy as sa
from alembic import op

revision = "057_drop_stage_opening_columns"
down_revision = "056_chapter_contract_relax"
branch_labels = None
depends_on = None

TABLE = "character_stage"
COLUMNS = ("opening_line", "opening_audio_url", "opening_audio_line")


def upgrade() -> None:
    for column in COLUMNS:
        op.drop_column(TABLE, column)


def downgrade() -> None:
    for column in COLUMNS:
        op.add_column(TABLE, sa.Column(column, sa.Text(), nullable=True))
