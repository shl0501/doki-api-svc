"""윤채린(아이돌)을 등록한다 — 캐릭터와 관계 단계 3개의 식별자를 발급한다.

사진·영상·음성과 chat-svc 대화 콘텐츠가 아직 없다. 그래서 **내린 채로**(`is_active`
false, 통화·채팅 꺼짐) 등록한다. 목록·탐색·쇼츠에 나오지 않는다(id 를 직접 치면 프로필은
열린다 — 유이·정다은과 같다). 자산과 대화 콘텐츠가 준비되면 그때 켠다.

UID 는 api-svc 가 발급한다 — 이 파일에 적힌 값이 그 발급이다. 환경마다 값이 달라지면
chat-svc 콘텐츠가 한 환경에서만 맞으므로, 모든 환경이 같은 값을 받도록 이름에서 만든
UUID(v5)를 쓴다(유이·정다은과 같은 방식). chat-svc 의 챕터 파일은 이 값을 받아 적는다.

**빈 DB 에서는 등록하지 않는다.** 새 환경은 이 뒤에 시드가 id 를 직접 넣는다. 여기서
먼저 번호를 받으면 시드 행과 겹쳐 시드가 그 행을 건너뛴다(이서연의 단계가 사라진다).
새 환경에는 다음 시드 묶음에 실려 온다.

프로필 카드와 만남 전 이야기는 배포 잡의 `scripts.load_stage_intro_panels` 가 채운다.
이미 같은 handle 이 있으면 아무것도 하지 않는다.

Revision ID: 109_register_yoon_chaerin
Revises: 108_character_profile_card
"""
from alembic import op
import sqlalchemy as sa

revision = "109_register_yoon_chaerin"
down_revision = "108_character_profile_card"
branch_labels = None
depends_on = None

HANDLE = "yoon-chaerin"
CHARACTER_UID = "6fce0054-6e09-5472-b1d5-a6e57bec43cf"

#: (stage_no, stage_uid, entry_relationship_stage, display_name, title, goal)
STAGES = [
    (1, "41be1bb6-ff88-5175-a4e4-d744dada628d", "STRANGER", "알아가는 중", "친해지기", "첫 팬사인회의 긴장을 서로 나누고, 팬이 된 이유를 자기 말로 전하며 이름을 기억에 남긴다"),
    (2, "68f45028-e5c7-51ce-9ecc-98b82b280844", "ACQUAINTANCE", "썸타는 중", "썸타기", "정해진 시간 없이 밤길을 걸으며 무대 밖의 일상과 취향을 나누고 서로를 궁금해한다"),
    (3, "96998b88-d56e-5d51-8266-c640deb873c9", "FLIRTING", "여자친구", "고백하기", "팬으로서의 응원과 개인적인 호감을 구분하고 서로 원하는 관계를 말한다"),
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
            "VALUES (:uid, :name, :handle, '여성', '24', '아이돌', '168cm', :hobby, :likes, "
            ":tagline, :description, :tmi, 'ALL', false, false, false) RETURNING id"
        ),
        {
            "uid": CHARACTER_UID,
            "name": "윤채린",
            "handle": HANDLE,
            "hobby": "밤 산책, 만화책, 작은 목소리로 흥얼거리기",
            "likes": "학교 앞 떡볶이, 막 마른 수건 냄새, 아무 일정 없는 아침",
            "tagline": "사인 한 장의 시간에, 내 이름을 기억해 준 사람.",
            "description": (
                "4인조 그룹의 데뷔 3년 차 멤버. 무대에서는 실수가 없지만 무대 밖에서는 인이어가 꼬이거나 "
                "간식을 못 뜯으면 바로 표정에 드러난다. 팬사인회에 처음 온 나의 긴장을 장난으로 풀어 주고, "
                "내 이름을 기억해 둔다."
            ),
            "tmi": "무대에 오르기 직전 인이어를 두 번 눌러 보는 습관이 있다.",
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
