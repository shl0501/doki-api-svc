"""character.chat_enabled — 채팅을 내보낼지 값으로 둔다 (ADR-0017)

지금까지 "이 캐릭터와 채팅해도 되는가"를 `character_chapter` 사본의 모양으로 매번
계산했다(`is_chat_ready`). 그 술어는 1~3번 CHAPTER + 4번 FREE_CHAT 편성과 `synced_at`
도장을 요구했는데, **그 사본에 쓰는 프로덕션 경로가 없다** — 도장을 찍던 sync 는 2026-09-01
과 09-04 에 이 서비스를 떠났다. 남의 콘텐츠를 우리 도장으로 검사하다가 2026-09-05 dev
스트리밍이 전량 409 로 막혔다.

`call_enabled` 와 같은 모양으로 값을 둔다. "챕터 행이 있다"와 "내보낼 준비가 됐다"는
다르다는 판단은 통화에서 이미 내렸고, 채팅에도 같은 이유가 적용된다.

새 캐릭터는 꺼진 채로 시작한다. 기존 행만 **지금 실제로 대화가 되던 캐릭터**를 켠다 —
옛 술어가 요구하던 FREE_CHAT 슬롯을 가진 캐릭터가 그것이다. 이 한 번의 데이터 작업으로
컷오버 시점 거동이 보존된다(런타임이 다시 편성을 보지는 않는다).

Revision ID: 054_character_chat_enabled
Revises: 053_opening_audio_cdn_rehost
"""

from alembic import op
import sqlalchemy as sa

revision = "054_character_chat_enabled"
down_revision = "053_opening_audio_cdn_rehost"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "character",
        sa.Column(
            "chat_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    # 백필: 옛 게이트를 통과하던 캐릭터만 켠다. 그 술어의 핵심 조건이 "4번 이상
    # FREE_CHAT 슬롯"이었으므로 그것으로 대신한다 — 1~3장만 있는 캐릭터는 위임 대상이
    # 아니었고, 켜 두면 chat-svc 404 가 사용자에게 502 로 나간다.
    op.execute(
        """
        UPDATE "character"
           SET chat_enabled = true
         WHERE EXISTS (
                 SELECT 1 FROM character_chapter
                  WHERE character_chapter.character_id = "character".id
                    AND character_chapter.mode = 'FREE_CHAT'
               )
        """
    )


def downgrade() -> None:
    op.drop_column("character", "chat_enabled")
