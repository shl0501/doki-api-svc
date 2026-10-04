"""dev 에서 윤채린을 보이게 한다 — 목록·프로필에 나온다. 통화·채팅은 그대로 꺼 둔다.

사용자가 2026-10-05 dev 에서 윤채린을 보이게 하라고 했다. 대표 사진(profile-photos 잡)과
프로필 카드·만남 전 이야기(stage-intro-panels 잡)는 이미 들어가 있다. 통화 영상·음성·
chat-svc 대화 콘텐츠는 아직 없으므로 `call_enabled`·`chat_enabled` 는 켜지 않는다 — 켜면
통화가 빈 화면으로 열리거나 채팅이 502 로 떨어진다.

탐색(스와이프) 피드는 탐색 영상(explore_video)이 있는 캐릭터만 싣는다. 윤채린은 아직 영상이
없어 탐색에는 나오지 않고, 캐릭터 목록과 프로필에 나온다.

085·086·104·105 와 같이 dev CDN 환경에서만 돈다. 운영은 건드리지 않는다.

Revision ID: 111_dev_show_yoon_chaerin
Revises: 110_clip_pick_guide
"""

from __future__ import annotations

import os

from alembic import op

revision = "111_dev_show_yoon_chaerin"
down_revision = "110_clip_pick_guide"
branch_labels = None
depends_on = None


def _is_dev() -> bool:
    return "cdn.dev.dokilabs.com" in os.getenv("CDN_BASE_URL", "")


def upgrade() -> None:
    if not _is_dev():
        return
    op.execute("UPDATE character SET is_active = true WHERE handle = 'yoon-chaerin'")


def downgrade() -> None:
    if not _is_dev():
        return
    op.execute("UPDATE character SET is_active = false WHERE handle = 'yoon-chaerin'")
