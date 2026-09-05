"""Keep only the real cross-column rule on the chapter ledger.

`ck_character_chapter_mode_contract`(052)는 편성을 스키마에 박아 두고 있었다 —
게이트 챕터는 1~3번이고 그 번호가 곧 진입 단계라는 표(1=STRANGER, 2=ACQUAINTANCE,
3=FLIRTING), 그리고 자유 통화는 4번 이상 DATING이라는 표다.

그건 스키마 불변식이 아니라 **편집 내용**이다. 캐릭터마다 챕터 수가 다를 수 있고
진입 단계도 기획이 정한다. 지금 이 제약은 "박세라만 4번 챕터를 갖는다"는 현재 편성을
DB가 강제하게 만들어, 편성을 바꾸려면 마이그레이션을 내야 한다.

남기는 것은 열 사이의 진짜 규칙 하나뿐이다 — **`turn_limit` 부재가 자유 통화의 유일한
판별자이고 `mode`는 그것과 어긋나면 안 된다**(chat-svc 집 규칙 §9-26과 같은 규칙).
`mode` 를 읽는 서빙 코드는 이미 없다(`chapter_catalog` 는 `turn_limit` 만 본다).

Revision ID: 056_character_chapter_mode_contract_relax
Revises: 055_member_chapter_settlement
Create Date: 2026-09-06
"""

from alembic import op

revision = "056_character_chapter_mode_contract_relax"
down_revision = "055_member_chapter_settlement"
branch_labels = None
depends_on = None

_RELAXED = "(mode = 'FREE_CHAT') = (turn_limit IS NULL)"

_ORIGINAL = """
(
  mode = 'CHAPTER'
  AND number BETWEEN 1 AND 3
  AND turn_limit IS NOT NULL
  AND (
    (number = 1 AND entry_stage = 'STRANGER') OR
    (number = 2 AND entry_stage = 'ACQUAINTANCE') OR
    (number = 3 AND entry_stage = 'FLIRTING')
  )
) OR (
  mode = 'FREE_CHAT'
  AND number >= 4
  AND entry_stage = 'DATING'
  AND turn_limit IS NULL
)
"""


def upgrade() -> None:
    op.drop_constraint(
        "ck_character_chapter_mode_contract", "character_chapter", type_="check"
    )
    op.create_check_constraint(
        "ck_character_chapter_mode_contract", "character_chapter", _RELAXED
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_character_chapter_mode_contract", "character_chapter", type_="check"
    )
    op.create_check_constraint(
        "ck_character_chapter_mode_contract", "character_chapter", _ORIGINAL
    )
