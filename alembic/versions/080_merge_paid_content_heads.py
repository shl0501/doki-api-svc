"""유료 콘텐츠 표시 분기와 최신 스키마 체인을 합친다.

`056_paid_content_flag`는 `069_shorts_sort_order`에서 병렬로 만들어져 일부 로컬 DB에
이미 적용됐다. 기존 revision을 다시 쓰지 않고 `079_video_chatting_status_check`와 merge해
새 설치와 기존 로컬 DB가 모두 같은 단일 head로 수렴하게 한다.
"""

revision = "080_merge_paid_content_heads"
down_revision = ("079_video_chatting_status_check", "056_paid_content_flag")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
