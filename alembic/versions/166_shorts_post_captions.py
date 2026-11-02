"""쇼츠·게시물 글을 채우고 짧은 글을 고친다 — 쌍을 같은 글로 둔다(2026-11-02 사용자 지시).

빈 글 17개를 채우고 기존 글 13개를 캐릭터 말투로 고친다. 언어별 글은
app/services/content_localization.py 의 _CAPTIONS 에 있다. downgrade 는 옛 글로 돌린다.

Revision ID: 166_shorts_post_captions
Revises: 165_home_rank_switches
Create Date: 2026-11-02
"""

import sqlalchemy as sa
from alembic import op


revision = "166_shorts_post_captions"
down_revision = "165_home_rank_switches"
branch_labels = None
depends_on = None

# (캐릭터 id, 미디어 id, 옛 글, 새 글)
CAPTIONS = (
    (4, 1745, None, "시험 끝난 밤은 원래 이렇게 노는 거야"),  # 쇼츠 #110
    (4, 1744, None, "내일 강의 9시. 그래도 오늘은 안 잔다"),  # 쇼츠 #109
    (4, 1172, "오랜만에 차려입고", "오늘 밤은 나랑 노는 걸로 정했어. 이의 없지?"),  # 쇼츠 #51
    (4, 1165, "쇼윈도 앞에서", "살 건 없어. 오늘 나 어떤지 보러 왔어"),  # 쇼츠 #49
    (5, 1749, None, "오늘은 아무 데도 안 나갈래. 일기만 쓰고 잘게"),  # 쇼츠 #114
    (5, 1748, None, "목도리 꺼낸 첫날. 오늘 일기 첫 줄은 이걸로"),  # 쇼츠 #113
    (5, 1725, None, "마음에 든 책은 왜 꼭 두 권 사고 싶을까"),  # 쇼츠 #90
    (5, 1723, None, "볕 드는 쪽에 앉아 있었어. 별일 없어서 좋은 날"),  # 쇼츠 #88
    (5, 1575, "서점 구경", "이 책 보니까 네 생각이 나서 한참 서 있었어"),  # 쇼츠 #59
    (5, 1578, None, "한 권만 사려고 왔는데 손에 벌써 두 권이야"),  # 쇼츠 #116
    (6, 1907, None, "자고 일어났는데 멜로디가 남아 있어서 녹음부터 했어"),  # 쇼츠 #122
    (6, 1906, None, "이 노래 아직 아무한테도 안 들려줬어"),  # 쇼츠 #121
    (6, 1905, None, "연습 쉬는 날인데 자꾸 흥얼거리게 돼"),  # 쇼츠 #120
    (6, 1904, None, "가사 한 줄만 더 쓰고 나가려고 했는데"),  # 쇼츠 #119
    (6, 1903, None, "무대 밖의 나는 대충 이래. 실망 안 했지?"),  # 쇼츠 #118
    (6, 1739, None, "노을 보고 있으면 괜히 가사가 써져"),  # 쇼츠 #104
    (6, 1738, None, "오늘은 목 쉬는 날. 말 대신 사진으로 할게"),  # 쇼츠 #103
    (6, 1185, "카페 바에서", "아이스 끊었다고 했는데… 오늘만 봐줘"),  # 쇼츠 #55
    (6, 1181, "카페 바에서", "합주 끝나고 여기서 가사 고치는 중"),  # 쇼츠 #54
    (6, 1154, "공원에서 소풍", "돗자리 깔고 앉았더니 허밍이 저절로 나와"),  # 쇼츠 #45
    (6, 1130, "합주실에서 잠깐", "합주 쉬는 시간. 목 풀다가 한 장"),  # 쇼츠 #35
    (8, 1908, None, "대본 들고 나왔는데 날씨가 연습을 안 시켜줘"),  # 쇼츠 #123
    (8, 1902, None, "오늘따라 대사가 하나도 안 외워져 😤"),  # 쇼츠 #117
    (8, 1752, "계획에 없던 산책", "꽃 보다가 대사를 까먹었어. 이래서 계획 없는 산책은 위험해"),  # 쇼츠 #115
    (8, 1726, None, "벤치에서 대사 한 번 더. 지나가던 분이 쳐다보셨어"),  # 쇼츠 #91
    (8, 1190, "햇살 좋은 오후", "눈 감으라길래 감았더니 또 볼 잡혔어"),  # 쇼츠 #58
    (8, 1189, "동네 산책", "이 손 뭐야. 표정 연습 중이었단 말이야"),  # 쇼츠 #57
    (8, 1123, "동네 한 바퀴", "한 바퀴만 돌자더니 왜 자꾸 잡는 건데"),  # 쇼츠 #32
    (8, 1106, "오늘 코디", "오디션 보러 가는 길. 이 정도면 붙겠지?"),  # 쇼츠 #31
    (8, 1048, "창가에서", "이 대사, 창밖 보면서 읽으면 좀 다르게 들려"),  # 쇼츠 #16
)


def _set_caption(character_id: int, media_id: int, caption: str | None) -> None:
    params = {"character_id": character_id, "media_id": media_id}
    op.execute(
        sa.text(
            "UPDATE shorts SET caption = :caption "
            "WHERE character_id = :character_id AND media_id = :media_id"
        ).bindparams(sa.bindparam("caption", caption, type_=sa.Text), **params)
    )
    op.execute(
        sa.text(
            "UPDATE gallery SET caption = :caption WHERE character_id = :character_id "
            "AND id IN (SELECT gallery_id FROM gallery_media WHERE media_id = :media_id)"
        ).bindparams(sa.bindparam("caption", caption, type_=sa.Text), **params)
    )


def upgrade() -> None:
    for character_id, media_id, _old, new in CAPTIONS:
        _set_caption(character_id, media_id, new)


def downgrade() -> None:
    for character_id, media_id, old, _new in CAPTIONS:
        _set_caption(character_id, media_id, old)
