"""만남 전 이야기와 프로필 카드를 DB에 적재한다(배포 잡이 매번 돌린다).

내용의 정본은 두 묶음 파일이다. 앱은 받은 패널을 순서대로 그리는 렌더러라, 이 파일을
고치고 배포하면 앱을 다시 내지 않고 화면이 바뀐다.

  data/approved_stage_stories.json    단계별 만남 전 이야기(독백·연락·선택·사진·도착)
  data/character_profile_cards.json   프로필 카드(MBTI·취향·단계별로 열리는 TMI·해시태그)

둘 다 한 항목이 (캐릭터, 언어) 단위다. `locale` 을 안 적으면 한국어(`ko`)다. 영어·일본어·힌디어는
같은 모양의 항목을 `"locale": "en"` / `"ja"` / `"hi"` 로 더하면 된다 — 없는 언어는 한국어로 떨어진다.

(캐릭터·단계·언어) 단위 전체 교체라 몇 번을 돌려도 같은 결과다. 그 환경에 없는 캐릭터는
건너뛴다.

실행:
  uv run python -m scripts.load_stage_intro_panels [--dry-run]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from sqlalchemy import create_engine, delete, select, update

from app.clients import build_s3_client
from app.config import get_settings
from app.models.character.character import Character
from app.models.character.character_profile_card import CharacterProfileCard
from app.models.member.content_locale import SUPPORTED_CONTENT_LOCALES
from app.services.character.profile_tags import tag_problem
from scripts.load_interactive_stage_stories import load_document, prepare_rows, replace_rows
from scripts.story_card_images import link_story_images

PROFILE_CARD_FILE = Path(__file__).resolve().parents[1] / "data/character_profile_cards.json"

#: 프로필 카드 한 줄에 실을 수 있는 칸. 묶음 파일의 키가 이 밖이면 적재를 거부한다 —
#: 오타 난 키가 조용히 버려지면 화면에 안 나오는 이유를 찾기 어렵다.
CARD_FIELDS = (
    "name", "tagline", "description", "job", "hobby", "likes", "tmi",
    "mbti", "favorite_foods", "favorite_drink", "dislikes", "ideal_date", "everyday_habit", "tmi_items",
    "tags",
)
#: 한국어 줄에서만 받는 칸. `character.height` 가 비어 있을 때만 채운다.
CARD_META = ("character_handle", "locale", "height")

#: 캐릭터 훅 한 줄(character.tagline). 상세 소개(description)는 건드리지 않는다.
TAGLINES = {
    2: "선배는 '말수가 적은 후배'라고만 했다. 그러나 말이 없는 것과 마음이 없는 것은, 다른 얘기였다.",
    4: "미국의 파티, 모두의 시선 한가운데서 분위기를 주도하던 그녀가 — 문득 한국말을 했다.",
    5: "모두가 아는 과 퀸카. 그런 그녀가 하필, 있는 듯 없는 듯하던 나에게 먼저 말을 걸었다.",
    6: "무대 위에선 제일 큰 목소리. 무대 아래에선 제일 솔직한 마음.",
}

# 통화 콘텐츠의 한국어 정본과 프로필 카드가 달라지지 않도록 기존 캐릭터 소개를 갱신한다.
# 신규 환경의 seed 뒤와 기존 환경의 반복 배포에서 같은 값으로 수렴한다.
CORE_PROFILE_UPDATES = {
    "seo-jian": {
        "tagline": "밤마다 옆집에서 들리던 울음소리. 알고 보니 대사를 연습하던 배우 지망생이었다.",
        "description": "오래된 빌라 304호에 사는 24살 배우 지망생. 집에서 오디션 대본을 연습하다 옆집 이웃과 처음 마주쳤다. 연습한 대사는 또렷하지만 자기 마음을 말할 때는 조금 머뭇거린다.",
        "job": "배우 지망생",
        "hobby": "대본 연습, 해질녘 골목 산책, 마음에 남는 대사 표시",
        "likes": "해질녘 골목 그림자, 상대의 말을 듣고 받는 연기, 작은 카페",
        "tmi": "밤에 대사 연습을 하다가 옆집에 소리가 들린다는 걸 뒤늦게 알았다.",
    },
}



def load_profile_cards(path: Path = PROFILE_CARD_FILE) -> list[dict]:
    cards = json.loads(path.read_text())["cards"]
    seen = set()
    for card in cards:
        locale = card.get("locale", "ko")
        key = (card["character_handle"], locale)
        if locale not in SUPPORTED_CONTENT_LOCALES:
            raise ValueError(f"unsupported locale: {key}")
        if key in seen:
            raise ValueError(f"duplicate profile card: {key}")
        seen.add(key)
        unknown = set(card) - set(CARD_FIELDS) - set(CARD_META)
        if unknown:
            raise ValueError(f"unknown profile card fields: {key} {sorted(unknown)}")
        for item in card.get("tmi_items") or []:
            if set(item) != {"text", "reveal_stage"} or not str(item["text"]).strip():
                raise ValueError(f"tmi item needs text and reveal_stage: {key}")
            if not isinstance(item["reveal_stage"], int) or not 0 <= item["reveal_stage"] <= 3:
                raise ValueError(f"reveal_stage must be 0..3: {key}")
        # 해시태그는 `#` 없이 최대 4개, 각 1~12자. DB CHECK(133)와 같은 규칙을 먼저 본다.
        problem = tag_problem(card.get("tags"))
        if problem:
            raise ValueError(f"bad profile card tags: {key} {problem}")
    return cards


def apply_profile_cards(conn, cards: list[dict], *, dry_run: bool = False) -> int:
    applied = 0
    for card in cards:
        locale = card.get("locale", "ko")
        row = conn.execute(
            select(Character.id, Character.height).where(Character.handle == card["character_handle"])
        ).first()
        if row is None:
            print(f"skip: 프로필 카드 {card['character_handle']} 캐릭터 없음")
            continue
        print(f"character {row.id} ({locale}): 프로필 카드 교체")
        applied += 1
        if dry_run:
            continue
        conn.execute(delete(CharacterProfileCard).where(
            CharacterProfileCard.character_id == row.id, CharacterProfileCard.locale == locale
        ))
        conn.execute(CharacterProfileCard.__table__.insert(), [
            {"character_id": row.id, "locale": locale, **{f: card.get(f) for f in CARD_FIELDS}}
        ])
        if locale == "ko" and card.get("height") and not row.height:
            conn.execute(update(Character).where(Character.id == row.id).values(height=card["height"]))
    return applied


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="쓰지 않고 무엇을 할지 출력만 한다")
    args = parser.parse_args(argv)

    # 묶음 파일을 먼저 검증한다 — 잘못된 내용이면 아무것도 쓰기 전에 멈춘다.
    document = load_document()
    cards = load_profile_cards()

    engine = create_engine(get_settings().database_url_sync, pool_pre_ping=True)
    with engine.begin() as conn:
        prepared = prepare_rows(conn, document, skip_missing=True)
        print(f"만남 전 이야기: 단계 {len(prepared)}개 / 패널 {sum(len(s['rows']) for s in prepared)}개 교체")
        if not args.dry_run:
            replace_rows(conn, prepared)

        # 사진 행을 미디어에 연결한다. 위에서 행을 통째로 다시 썼으므로 매번 다시 잇는다 —
        # 시드·마이그레이션이 넣은 행(옛 넘김 장 포함)도 여기서 함께 이어진다.
        # 진입점이 외부 클라이언트를 만든다(ADR-0035 X3).
        link_story_images(
            conn, dry_run=args.dry_run, s3_client=build_s3_client(get_settings())
        )

        apply_profile_cards(conn, cards, dry_run=args.dry_run)

        for character_id, tagline in TAGLINES.items():
            print(f"character {character_id}: tagline 갱신")
            if args.dry_run:
                continue
            conn.execute(
                update(Character).where(Character.id == character_id).values(tagline=tagline)
            )
        for handle, values in CORE_PROFILE_UPDATES.items():
            print(f"character {handle}: 기본 소개 갱신")
            if args.dry_run:
                continue
            conn.execute(update(Character).where(Character.handle == handle).values(**values))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
