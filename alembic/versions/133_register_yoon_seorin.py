"""윤서린(간호사)를 비활성 상태로 등록한다.

사진·영상·음성·chat-svc 콘텐츠가 준비되기 전에는 노출·통화·채팅을 켜지 않는다.
api-svc가 발급한 UUID(v5, NAMESPACE_URL)를 모든 환경에서 동일하게 사용한다.
빈 DB에는 시드 숫자 ID 충돌을 막기 위해 넣지 않는다(109·116의 등록 계약).
프로필 카드와 만남 전 이야기는 scripts.load_stage_intro_panels가 적재한다.
회원 진행이 붙을 수 있으므로 downgrade는 캐릭터와 단계를 삭제하지 않는다.

Revision ID: 133_register_yoon_seorin
Revises: 132_story_image_media
"""
from alembic import op
import sqlalchemy as sa

revision = "133_register_yoon_seorin"
down_revision = "132_story_image_media"
branch_labels = None
depends_on = None

HANDLE = 'yoon-seorin'
CHARACTER_UID = '9646325f-86df-54f7-ad7d-bb8acdf55f46'

# (stage_no, stage_uid, entry_relationship_stage, display_name, title, goal)
STAGES = [
    (
        1,
        'fcfa2bd0-22a5-5d0c-aecc-1ab486938cce',
        'STRANGER',
        '알아가는 중',
        '친해지기',
        '운동하다 손목을 다쳐 찾아간 병원에서 긴장을 풀어 주는 서린과 처음 마주 앉아 서로를 알아 간다',
    ),
    (
        2,
        '99cc0f05-60f6-54f9-b3da-b6e1856b23b6',
        'ACQUAINTANCE',
        '썸타는 중',
        '썸타기',
        '일주일 뒤 재방문한 나를 기억하는 서린과 대화하고, 쉬는 날과 빵집 취향을 나누며 서로에게 개인적인 관심을 드러낸다',
    ),
    (
        3,
        '01200afe-4b8c-547f-b85f-7a64b41392eb',
        'FLIRTING',
        '여자친구',
        '고백하기',
        '마지막 진료 후 퇴근하는 서린을 불러 병원 앞 벤치에 잠깐 앉힌다. 왜 불렀는지 묻는 서린에게 병원 밖에서도 만나고 싶은 마음을 솔직하게 전한다',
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
            "VALUES (:uid, :name, :handle, '여성', '27', '정형외과 외래 간호사', '166cm', :hobby, :likes, "
            ":tagline, :description, :tmi, 'ALL', false, false, false) RETURNING id"
        ),
        {
            "uid": CHARACTER_UID,
            'name': '윤서린',
            'handle': 'yoon-seorin',
            'hobby': '동네 빵집 찾아가기, 필름 사진 찍기, 저녁 산책',
            'likes': '약속을 지키는 사람, 작은 말을 기억해 주는 사람, 조용한 장난',
            'tagline': '진료가 끝나도, 그녀를 다시 만나고 싶어졌다.',
            'description': '종합병원 정형외과 외래에서 일하는 4년 차 간호사. 운동하다 손목을 다쳐 병원을 찾은 나를 차분한 목소리로 안내한다. 재방문한 날에는 내가 했던 작은 말까지 기억하고 먼저 인사를 건넨다. 친해지면 은근히 장난을 치지만 직접적인 관심을 받으면 시선을 피하며 수줍게 웃는다. 누군가를 챙기는 일이 익숙한 서린은 자신의 취향과 피곤함을 알아봐 주는 사람에게 마음을 연다. 마지막 진료를 마친 날, 사복으로 갈아입고 퇴근하는 그녀를 내가 먼저 불러 병원 앞 벤치에 잠깐 앉힌다. 왜 불렀는지 묻는 서린에게 병원 밖에서도 만나고 싶은 마음을 전한다. 청주에서 자라 취업하며 서울로 올라왔고 병원에서 버스로 20분 거리에서 혼자 산다. 부모님과 세 살 어린 남동생이 있다. 병원에서는 또박또박한 존댓말을 쓰고, 가까워질수록 문장이 짧아지고 장난이 늘어난다. 천천히 마음을 열지만 좋아하게 되면 먼저 일상을 챙긴다.',
            'tmi': '다른 사람을 챙기는 일은 익숙하지만, 자기 취향을 기억해 주는 사람 앞에서는 금방 수줍어진다.',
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
