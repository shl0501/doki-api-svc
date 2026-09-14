"""Constrain video_chatting.status to the four documented values."""

import sqlalchemy as sa

from alembic import op

#: 병렬 작업 안내에 따른 임시 체인 연결이다. 다른 두 세션도 각자 마이그레이션을
#: 061 뒤에 붙이므로, 통합 담당자가 세 head 를 다시 한 줄로 잇는다.
revision = "064_video_chatting_status_check"
down_revision = "061_chat_history_refs"
branch_labels = None
depends_on = None


def upgrade():
    # 1) 백필. status 는 지금까지 자유 문자열이라 NULL 이 남아 있을 수 있다.
    #    타임스탬프가 실제 상태의 원천이다 — `start_call` 은 started_at 과 함께
    #    행을 만들고(그래서 진행 중 통화는 started_at 있고 ended_at 없다),
    #    모든 종료 경로(end_call · abandon_call · finalization)는 ended_at 을 세팅한다.
    #    started_at 도 ended_at 도 없는 행은 수신 통화 배너(status='requested')뿐이다.
    #    이미 유효한 값이 박혀 있으면 덮지 않는다 — DECLINED 처럼 타임스탬프로
    #    복원할 수 없는 값이 지워지면 안 된다. NULL 이거나 규칙 밖 값일 때만 채운다.
    op.execute(
        """
        UPDATE video_chatting
           SET status = CASE
                 WHEN ended_at IS NOT NULL THEN 'ended'
                 WHEN started_at IS NOT NULL THEN 'active'
                 ELSE 'requested'
               END
         WHERE status IS NULL
            OR status NOT IN ('requested', 'active', 'ended', 'declined')
        """
    )
    # 2) NOT NULL — 통화 행을 만드는 코드가 상태를 반드시 지정하게 못 박는다.
    op.alter_column(
        "video_chatting",
        "status",
        existing_type=sa.String(20),
        nullable=False,
    )
    # 3) CHECK — 허용 값 네 개 밖의 문자열을 거부한다.
    op.create_check_constraint(
        "ck_video_chatting_status",
        "video_chatting",
        "status IN ('requested', 'active', 'ended', 'declined')",
    )


def downgrade():
    op.drop_constraint("ck_video_chatting_status", "video_chatting", type_="check")
    op.alter_column(
        "video_chatting",
        "status",
        existing_type=sa.String(20),
        nullable=True,
    )
