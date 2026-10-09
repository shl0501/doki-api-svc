"""프로필 카드에 언어별 해시태그(`tags`)를 더한다.

앱·웹은 `#태그` 칩을 API 의 `tags` 로 그리고, 비어 있으면 한국어 `hobby` 문장에서
낱말을 뽑아 대신 쓴다. 탐색의 `tags` 는 탐색 영상의 media_tag 였는데 실제로는 늘
비어 있었다. 캐릭터의 성격·분위기·관심사를 언어마다 직접 적어 두는 자리를 카드에 둔다.

- `tags` 는 JSON 배열(없으면 NULL). 최대 4개, 각 항목은 1~12자 문자열이며 공백만이거나
  `#` 을 담을 수 없다. `#` 은 화면이 붙인다.
- 제약은 PostgreSQL CHECK 로 건다. 묶음 로더도 같은 규칙을 먼저 검사한다.

Revision ID: 134_profile_card_tags
Revises: 132_story_image_media
Create Date: 2026-10-09
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "134_profile_card_tags"
down_revision = "133_register_yoon_seorin"
branch_labels = None
depends_on = None

TABLE = "character_profile_card"
CHECK_NAME = "ck_character_profile_card_tags"
# CHECK 안에서는 하위 질의를 못 쓰므로 jsonpath 로 항목을 훑는다(둘 다 IMMUTABLE).
# 비배열에 jsonb_array_length 를 부르면 오류라 CASE 로 먼저 모양을 가른다.
CHECK_SQL = (
    "tags IS NULL OR CASE WHEN jsonb_typeof(tags) = 'array' THEN "
    "jsonb_array_length(tags) <= 4 "
    "AND NOT jsonb_path_exists(tags, '$[*] ? (@.type() != \"string\")') "
    "AND NOT jsonb_path_exists(tags, "
    "'$[*] ? (!(@ like_regex \"^[^#]{1,12}$\" && @ like_regex \"[^[:space:]]\"))') "
    "ELSE false END"
)


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("tags", postgresql.JSONB(none_as_null=True), nullable=True))
    op.create_check_constraint(CHECK_NAME, TABLE, CHECK_SQL)


def downgrade() -> None:
    op.drop_constraint(CHECK_NAME, TABLE, type_="check")
    op.drop_column(TABLE, "tags")
