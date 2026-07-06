"""ERD v2 — 피드 제거, 쇼츠·세션 신설, 채팅 로그 통합, 테이블명 정정

주의: post·post_media·post_like·video_chatting_history의 행 데이터는 영구 삭제된다
(video_chatting_history → chatting_history 데이터 이관은 수행하지 않음 — 의도된 결정).
downgrade는 스키마만 복원하며 데이터는 돌아오지 않는다.

Revision ID: 009_erd_v2
Revises: 008_character_handle
Create Date: 2026-07-07

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "009_erd_v2"
down_revision: Union[str, None] = "008_character_handle"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ── 테이블명 오타 정정 (이후 DDL은 새 이름 기준) ──
    # 옛 인덱스(ix_vedio_chatting_*)는 이름만 남고 기능에는 영향 없어 그대로 둔다.
    op.rename_table("vedio_chatting", "video_chatting")

    # ── 삭제: 피드 도메인 (자식 → 부모 순) ──
    op.drop_index(op.f("ix_post_like_post_id"), table_name="post_like")
    op.drop_index(op.f("ix_post_like_member_id"), table_name="post_like")
    op.drop_table("post_like")
    op.drop_index(op.f("ix_post_media_post_id"), table_name="post_media")
    op.drop_index(op.f("ix_post_media_media_id"), table_name="post_media")
    op.drop_table("post_media")
    op.drop_index(op.f("ix_post_character_id"), table_name="post")
    op.drop_table("post")

    # ── 삭제: 통화 로그 통합으로 불필요 ──
    op.drop_index(
        op.f("ix_video_chatting_history_video_chatting_id"),
        table_name="video_chatting_history",
    )
    op.drop_table("video_chatting_history")

    # ── 신설: shorts ──
    op.create_table(
        "shorts",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("character_id", sa.BigInteger(), nullable=False),
        sa.Column("media_id", sa.BigInteger(), nullable=False),
        sa.Column("caption", sa.Text(), nullable=True),
        sa.Column("sound", sa.String(length=255), nullable=True),
        sa.Column("like_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("comment_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["character_id"], ["character.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["media_id"], ["media.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_shorts_character_id"), "shorts", ["character_id"], unique=False)
    op.create_index(op.f("ix_shorts_media_id"), "shorts", ["media_id"], unique=False)

    op.create_table(
        "shorts_like",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("shorts_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(["member_id"], ["member.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["shorts_id"], ["shorts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "member_id", "shorts_id", name="uq_shorts_like_member_shorts"
        ),
    )
    op.create_index(
        op.f("ix_shorts_like_member_id"), "shorts_like", ["member_id"], unique=False
    )
    op.create_index(
        op.f("ix_shorts_like_shorts_id"), "shorts_like", ["shorts_id"], unique=False
    )

    # ── 신설: auth_session ──
    op.create_table(
        "auth_session",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("refresh_token_hash", sa.String(length=255), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["member_id"], ["member.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_auth_session_member_id"), "auth_session", ["member_id"], unique=False
    )
    op.create_index(
        op.f("ix_auth_session_refresh_token_hash"),
        "auth_session",
        ["refresh_token_hash"],
        unique=True,
    )
    op.create_index(
        op.f("ix_auth_session_expires_at"), "auth_session", ["expires_at"], unique=False
    )

    # ── 컬럼 추가 ──
    op.add_column(
        "character",
        sa.Column(
            "is_online", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
    )
    # 기존 행은 마이그레이션 시점 now()로 백필됨 — 커서 페이지네이션 구현 시 id 타이브레이커 필수
    op.add_column(
        "chatting_history",
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_chatting_history_room_created",
        "chatting_history",
        ["chatting_room_id", "created_at"],
    )
    op.add_column(
        "chatting_history",
        sa.Column("video_chatting_id", sa.BigInteger(), nullable=True),
    )
    op.create_index(
        op.f("ix_chatting_history_video_chatting_id"),
        "chatting_history",
        ["video_chatting_id"],
        unique=False,
    )
    op.create_foreign_key(
        "fk_chatting_history_video_chatting",
        "chatting_history",
        "video_chatting",
        ["video_chatting_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column(
        "video_chatting", sa.Column("status", sa.String(length=20), nullable=True)
    )
    op.add_column("gallery", sa.Column("caption", sa.Text(), nullable=True))
    op.add_column(
        "gallery",
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )

    # ── 제약 보강 ──
    # 중복 팔로우 정리 (제약 추가 전 선행 — 없으면 populated DB에서 실패)
    op.execute(
        "DELETE FROM character_follow a USING character_follow b "
        "WHERE a.id > b.id AND a.member_id = b.member_id "
        "AND a.character_id = b.character_id"
    )
    op.create_unique_constraint(
        "uq_character_follow_member_character",
        "character_follow",
        ["member_id", "character_id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_character_follow_member_character", "character_follow", type_="unique"
    )

    op.drop_column("gallery", "created_at")
    op.drop_column("gallery", "caption")
    op.drop_column("video_chatting", "status")
    op.drop_constraint(
        "fk_chatting_history_video_chatting", "chatting_history", type_="foreignkey"
    )
    op.drop_index(
        op.f("ix_chatting_history_video_chatting_id"), table_name="chatting_history"
    )
    op.drop_column("chatting_history", "video_chatting_id")
    op.drop_index("ix_chatting_history_room_created", table_name="chatting_history")
    op.drop_column("chatting_history", "created_at")
    op.drop_column("character", "is_online")

    op.drop_index(op.f("ix_auth_session_expires_at"), table_name="auth_session")
    op.drop_index(op.f("ix_auth_session_refresh_token_hash"), table_name="auth_session")
    op.drop_index(op.f("ix_auth_session_member_id"), table_name="auth_session")
    op.drop_table("auth_session")

    op.drop_index(op.f("ix_shorts_like_shorts_id"), table_name="shorts_like")
    op.drop_index(op.f("ix_shorts_like_member_id"), table_name="shorts_like")
    op.drop_table("shorts_like")
    op.drop_index(op.f("ix_shorts_media_id"), table_name="shorts")
    op.drop_index(op.f("ix_shorts_character_id"), table_name="shorts")
    op.drop_table("shorts")

    # 테이블명 원복 (이후 video_chatting_history 재생성이 옛 이름을 FK로 참조)
    op.rename_table("video_chatting", "vedio_chatting")

    # 피드·통화 히스토리 테이블 복원 (008 시점 정의 기준: 002/004/006/007 참조)
    op.create_table(
        "post",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("character_id", sa.BigInteger(), nullable=False),
        sa.Column("likes", sa.Integer(), nullable=True),
        sa.Column("content", sa.Text(), nullable=True),
        sa.Column("type", sa.String(length=50), nullable=True),
        sa.Column("visibility", sa.String(length=50), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["character_id"], ["character.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_post_character_id"), "post", ["character_id"], unique=False)
    op.create_table(
        "post_media",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("post_id", sa.BigInteger(), nullable=False),
        sa.Column("media_id", sa.BigInteger(), nullable=False),
        sa.Column("content_order", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["media_id"], ["media.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["post_id"], ["post.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_post_media_media_id"), "post_media", ["media_id"], unique=False)
    op.create_index(op.f("ix_post_media_post_id"), "post_media", ["post_id"], unique=False)
    op.create_table(
        "post_like",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("post_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(["member_id"], ["member.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["post_id"], ["post.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_post_like_member_id"), "post_like", ["member_id"], unique=False)
    op.create_index(op.f("ix_post_like_post_id"), "post_like", ["post_id"], unique=False)
    op.create_table(
        "video_chatting_history",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("video_chatting_id", sa.BigInteger(), nullable=False),
        sa.Column("content", sa.Text(), nullable=True),
        sa.Column("sender_type", sa.String(length=50), nullable=True),
        sa.ForeignKeyConstraint(
            ["video_chatting_id"], ["vedio_chatting.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_video_chatting_history_video_chatting_id"),
        "video_chatting_history",
        ["video_chatting_id"],
        unique=False,
    )
