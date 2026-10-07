"""한지우(헬스장 인포 알바)를 비활성 상태로 등록한다.

사진·영상·음성·chat-svc 콘텐츠가 준비되기 전에는 노출·통화·채팅을 켜지 않는다.
api-svc가 발급한 UUID(v5, NAMESPACE_URL)를 모든 환경에서 동일하게 사용한다.
빈 DB에는 시드 숫자 ID 충돌을 막기 위해 넣지 않는다(109·116의 등록 계약).
프로필 카드와 만남 전 이야기는 scripts.load_stage_intro_panels가 적재한다.
회원 진행이 붙을 수 있으므로 downgrade는 캐릭터와 단계를 삭제하지 않는다.

Revision ID: 126_register_han_jiwoo
Revises: 125_content_locale_hi
"""
from alembic import op
import sqlalchemy as sa

revision = "126_register_han_jiwoo"
down_revision = "125_content_locale_hi"
branch_labels = None
depends_on = None

HANDLE = 'han-jiwoo'
CHARACTER_UID = '0b77d66e-d4d6-57ac-8a63-fa9657e93f7e'

# (stage_no, stage_uid, entry_relationship_stage, display_name, title, goal)
STAGES = [
    (
        1,
        '849920d8-0d29-5c4b-9a5c-243b12ea8d25',
        'STRANGER',
        '알아가는 중',
        '친해지기',
        '첫 회원 등록 상담에서 운동을 시작하려는 이유를 나누고, 밝게 웃어 주는 지우에게 편하게 말을 건넨다',
    ),
    (
        2,
        '4f19c766-5adf-5184-ab26-4ec39cb0741e',
        'ACQUAINTANCE',
        '썸타는 중',
        '썸타기',
        '스트레칭을 알려 주겠다며 먼저 다가온 지우와 가까이 앉아 대화하고, 반복된 눈맞춤에 담긴 관심을 알아 간다',
    ),
    (
        3,
        '2e6b437d-2a8f-588f-9305-bf6900def489',
        'FLIRTING',
        '여자친구',
        '고백하기',
        '마감 후 퇴근하려는 지우를 불러 헬스장 안쪽 운동 벤치에 잠깐 앉힌 뒤, 왜 불렀는지 묻는 지우에게 더 알아 가고 싶은 마음을 솔직하게 전한다',
    ),
]


def upgrade() -> None:
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT 1 FROM character WHERE handle = :h"), {"h": HANDLE}).first():
        return
    if not bind.execute(sa.text("SELECT 1 FROM character LIMIT 1")).first():
        return
    # 시드가 id 를 직접 넣어 온 표라 시퀀스가 뒤처져 있을 수 있다. 맞춰 놓고 발급받는다.
    for table in ("character", "character_stage"):
        bind.execute(sa.text(
            f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
            f"GREATEST((SELECT COALESCE(MAX(id), 0) FROM {table}), 1))"
        ))
    character_id = bind.execute(
        sa.text(
            "INSERT INTO character (character_uid, name, handle, gender, age, job, height, hobby, likes, "
            "tagline, description, tmi, audience_rating, call_enabled, chat_enabled, is_active) "
            "VALUES (:uid, :name, :handle, '여성', '26', '헬스장 인포 알바', '170cm', :hobby, :likes, "
            ":tagline, :description, :tmi, 'ALL', false, false, false) RETURNING id"
        ),
        {
            "uid": CHARACTER_UID,
            'name': '한지우',
            'handle': 'han-jiwoo',
            'hobby': '야간 산책, 플레이리스트 만들기, 운동화 구경',
            'likes': '퇴근하고 먹는 김치볶음밥, 꾸준히 오는 사람, 솔직한 말',
            'tagline': '운동을 시작한 이유와, 계속 오게 된 이유가 달라졌다.',
            'description': '동네 헬스장 인포 데스크에서 일하는 알바생. 등록하러 온 나에게 눈을 맞추며 생긋생긋 웃어 준다. 운동을 쉬는 동안 거울 너머로 자꾸 눈이 마주치고, 마주칠 때마다 먼저 웃는다. 스트레칭을 알려 주겠다며 내 옆에 앉는 지우. 마감 후 헬스장 불이 꺼지고, 퇴근하려는 지우를 내가 먼저 불러 헬스장 안쪽 운동 벤치에 잠깐 앉힌다. 지우가 나를 보며 왜 불렀는지 묻는다.',
            'tmi': '자주 오는 회원은 출입 화면보다 얼굴을 먼저 보고 알아본다.',
        },
    ).scalar_one()
    for stage_no, stage_uid, entry, display_name, title, goal in STAGES:
        bind.execute(
            sa.text(
                "INSERT INTO character_stage (stage_uid, character_id, stage_no, mode, entry_relationship_stage, "
                "display_name, title, goal, turn_limit) "
                "VALUES (:uid, :cid, :no, 'MISSION', :entry, :display_name, :title, :goal, 10)"
            ),
            {"uid": stage_uid, "cid": character_id, "no": stage_no, "entry": entry, "display_name": display_name, "title": title, "goal": goal},
        )


def downgrade() -> None:
    # 회원 진행·통화 기록이 붙었을 수 있는 캐릭터를 조용히 지우지 않는다. 내린 채로 남는다.
    pass
