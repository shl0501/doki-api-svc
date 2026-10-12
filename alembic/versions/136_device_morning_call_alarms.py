"""기기별 '이 모닝콜은 기기 알람으로 울린다' 표시(`member_device.morning_call_alarms`).

왜: iOS 앱은 서버 모닝콜 예약을 AlarmKit 기기 알람으로 똑같이 건다. 앱이 꺼져 있으면 그 알람과
서버 푸시 소리(`default`)가 같은 시각에 함께 울린다. 앱이 알람 예약에 성공한 예약만
`{schedule_id: revision}` 으로 알려 오면, 발송기는 그 기기·그 버전의 회차 푸시를 소리 없이
(passive) 보낸다. 같은 회원의 다른 기기(Android·알람 권한을 거부한 iOS)는 이 값이 비어 있어
지금처럼 소리 푸시를 받는다.

- NULL: 기기 알람을 쓰지 않는 기기(기본값). 발송·동작이 이전과 같다.
- `{}`: 알람을 쓰지만 걸린 모닝콜이 없다. 일정이 바뀌면 조용한 동기화 푸시만 받는다.

되돌리기: 컬럼을 내린다. 모든 기기가 다시 소리 푸시를 받는다(알람과 겹쳐 울리던 예전 상태).

Revision ID: 136_device_morning_call_alarms
Revises: 135_hide_retired_on_web
Create Date: 2026-10-12
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "136_device_morning_call_alarms"
down_revision = "135_hide_retired_on_web"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "member_device",
        sa.Column(
            "morning_call_alarms",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("member_device", "morning_call_alarms")
