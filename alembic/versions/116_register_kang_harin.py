"""강하린(치어리더)을 등록한다 — 캐릭터와 관계 단계 3개의 식별자를 발급한다.

사진·영상·음성과 chat-svc 대화 콘텐츠가 아직 없다. 그래서 **내린 채로**(`is_active`
false, 통화·채팅 꺼짐) 등록한다(윤채린 109 와 같다). 자산과 대화 콘텐츠가 준비되면 켠다.

UID 는 api-svc 가 발급한다 — 이 파일에 적힌 값이 그 발급이다. 모든 환경이 같은 값을 받도록
이름에서 만든 UUID(v5, NAMESPACE_URL, `https://dokilabs.com/characters/{handle}` ·
`…/stages/{n}`)를 쓴다. chat-svc 의 챕터 파일은 이 값을 받아 적는다.

**빈 DB 에서는 등록하지 않는다.** 새 환경은 이 뒤에 시드가 id 를 직접 넣는다(109 와 같은 이유).

프로필 카드와 만남 전 이야기는 배포 잡의 `scripts.load_stage_intro_panels` 가 채운다.
이미 같은 handle 이 있으면 아무것도 하지 않는다.

Revision ID: 116_register_kang_harin
Revises: 115_remote_config_admin
"""
from alembic import op
import sqlalchemy as sa

revision = "116_register_kang_harin"
down_revision = "115_remote_config_admin"
branch_labels = None
depends_on = None

HANDLE = "kang-harin"
CHARACTER_UID = "904e0558-b2d9-5928-ad8f-eca044922d80"

#: (stage_no, stage_uid, entry_relationship_stage, display_name, title, goal)
STAGES = [
    (1, "6b874d39-e99c-55a0-b051-864b04ac9075", "STRANGER", "알아가는 중", "친해지기", "응원석에서 생긴 작은 인연을 계기로, 무대 위 치어리더가 아닌 하린 자신이 궁금해지게 한다"),
    (2, "3ad85a55-6810-5563-b05f-4db84af453b4", "ACQUAINTANCE", "썸타는 중", "썸타기", "연습이 끝난 늦은 밤, 응원 뒤의 피로와 진짜 하고 싶은 일을 나누며 서로를 더 알아 간다"),
    (3, "ebf74ee9-41e7-56b1-bbd1-53c7e0321af0", "FLIRTING", "여자친구", "고백하기", "수천 명을 향한 응원이 아니라, 한 사람에게만 하는 마음을 서로 말한다"),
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
            "VALUES (:uid, :name, :handle, '여성', '23', '치어리더', '166cm', :hobby, :likes, "
            ":tagline, :description, :tmi, 'ALL', false, false, false) RETURNING id"
        ),
        {
            "uid": CHARACTER_UID,
            "name": "강하린",
            "handle": HANDLE,
            "hobby": "응원 안무 짜기, 경기 끝난 뒤 하이라이트 다시 보기, 편의점 신상 털기",
            "likes": "9회말 역전, 연습 끝나고 먹는 컵라면, 비 갠 뒤의 야구장 냄새",
            "tagline": "수만 명을 향해 웃던 사람이, 나 한 명을 보고 웃었다.",
            "description": (
                "프로야구단 응원단 4년 차 치어리더. 단상 위에서는 지치지 않는 에너지로 관중을 이끌지만, "
                "단상을 내려오면 발목 테이핑을 풀며 조용히 한숨을 쉰다. 응원 동작을 틀리는 나를 단상에서 "
                "발견하고, 웃으며 따라 하라고 신호를 보낸다."
            ),
            "tmi": "경기 전 신발 끈을 두 번씩 다시 묶는다. 그래야 넘어지지 않는다고 믿는다.",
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
