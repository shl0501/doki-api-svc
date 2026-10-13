"""Register Jung Daon and her ordered authoring slots, initially unavailable.

The character is web-visible while inactive. Calling and delegated chat stay off
until the matching chat release, voice, and media are verified in the environment.

Revision ID: 139_register_jung_daon
Revises: 138_drop_member_content_locale
"""

from uuid import NAMESPACE_URL, uuid5

from alembic import op
import sqlalchemy as sa

revision = "139_register_jung_daon"
down_revision = "138_drop_member_content_locale"
branch_labels = None
depends_on = None

HANDLE = "jung-daon"
CHARACTER_UID = str(uuid5(NAMESPACE_URL, "https://dokilabs.com/characters/jung-daon"))
STAGES = (
    (1, "MISSION", "STRANGER", "알아가는 중", "친해지기", "석 달째 단골인 카페에서 마감 직전 다온에게 처음으로 개인적인 말을 건넨다.", 10),
    (2, "MISSION", "ACQUAINTANCE", "썸타는 중", "썸타기", "쉬는 날 함께 카페를 돌며 다온의 취향을 알아 가고 솔직한 마음을 표현한다.", 10),
    (3, "MISSION", "FLIRTING", "여자친구", "고백하기", "한강에서 다온이 직접 내린 커피를 마시며 서로의 마음을 확인한다.", 10),
    (4, "FREE_CHAT", "DATING", "자유 통화", "다온과 대화하기", "서로의 일상과 카페 이야기를 자유롭게 나눈다.", None),
)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT 1 FROM character WHERE handle = :handle"), {"handle": HANDLE}).first():
        return
    if not bind.execute(sa.text("SELECT 1 FROM character LIMIT 1")).first():
        return
    for table in ("character", "character_stage"):
        bind.execute(sa.text(
            f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
            f"GREATEST((SELECT COALESCE(MAX(id), 0) FROM {table}), 1))"
        ))
    for table in ("character_voice", "character_voice_language"):
        bind.execute(sa.text(
            f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
            f"GREATEST((SELECT COALESCE(MAX(id), 0) FROM {table}), 1))"
        ))
    voice_bundle_id = bind.execute(
        sa.text("INSERT INTO character_voice (name) VALUES (:name) RETURNING id"),
        {"name": HANDLE},
    ).scalar_one()
    bind.execute(sa.text(
        "INSERT INTO character_voice_language (character_voice_id, language, voice_id) "
        "VALUES (:bundle_id, 'ko', :voice_id)"
    ), {"bundle_id": voice_bundle_id, "voice_id": "61a12029-bc92-4753-97b5-1eb3c71b962c"})
    character_id = bind.execute(sa.text(
        "INSERT INTO character (character_uid, name, handle, gender, age, job, height, hobby, likes, "
        "tagline, description, tmi, audience_rating, voice_id, call_enabled, chat_enabled, is_active) "
        "VALUES (:uid, :name, :handle, '여성', '24', :job, '162cm', :hobby, :likes, "
        ":tagline, :description, :tmi, 'ALL', :voice_id, false, false, false) RETURNING id"
    ), {
        "uid": CHARACTER_UID,
        "name": "정다온",
        "handle": HANDLE,
        "job": "카페 알바생 (바리스타 4년 차)",
        "hobby": "마감 후 신메뉴 실험, 다른 카페 원두 맛보기, 라테아트 연습",
        "likes": "비 오는 날 마감 직전의 카페, 잘 추출된 첫 잔, 단골의 늘 먹던 주문",
        "tagline": "석 달 동안 주문만 받던 사람이, 오늘 내 컵에 처음으로 한 줄을 적었다.",
        "description": "회사 앞 작은 카페에서 일하는 바리스타. 말수가 적고 무뚝뚝해 보이지만 단골의 주문과 그날 컨디션을 기억한다. 마음에 드는 사람은 말보다 음료로 챙긴다. 언젠가 자기 카페를 열고 싶어 마감 후 신메뉴를 시험한다.",
        "tmi": "단골의 주문은 얼굴보다 먼저 외운다.",
        "voice_id": voice_bundle_id,
    }).scalar_one()
    for no, mode, entry, display_name, title, goal, turn_limit in STAGES:
        bind.execute(sa.text(
            "INSERT INTO character_stage (stage_uid, character_id, stage_no, mode, entry_relationship_stage, "
            "display_name, title, goal, turn_limit) "
            "VALUES (:uid, :character_id, :no, :mode, :entry, :display_name, :title, :goal, :turn_limit)"
        ), {
            "uid": str(uuid5(NAMESPACE_URL, f"https://dokilabs.com/characters/{HANDLE}/stages/{no}")),
            "character_id": character_id,
            "no": no,
            "mode": mode,
            "entry": entry,
            "display_name": display_name,
            "title": title,
            "goal": goal,
            "turn_limit": turn_limit,
        })


def downgrade() -> None:
    # Member progress can refer to this ledger. Deactivate through operations.
    pass
