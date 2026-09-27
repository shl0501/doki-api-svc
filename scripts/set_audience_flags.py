"""성인 등급 지정을 DB에 반영한다 — 배포 잡(audience-flags)용.

App Store 재심사(1.1.4) 대응: 성인 콘텐츠는 웹 전용으로 돌리고, 앱(iOS·AND)과
비인증 회원에게는 보이지 않게 한다. 전수 검수(2026-09-26, 155장) 결과가 근거다.

- **캐릭터 단위**: 컨셉 자체가 선정적인 캐릭터는 통째로 ADULT — 박세라(클럽),
  한소민(침대·란제리), 정다은(수영장 비키니). 프로필·스테이지·쇼츠·갤러리·
  채팅·통화·상품이 전부 캐릭터 등급을 따라 잠긴다.
  서지안은 처음 목록에 있었으나 검수 근거가 없어 복권됐다(RESTORED_CHARACTERS).
- **항목 단위**: 전체 이용가로 남는 캐릭터의 성인용 몇 편만 ADULT — 이서연·이하은.

캐릭터는 이름으로 찾는다(id 는 시드 재구성 때 밀릴 수 있다). 쇼츠·게시글은 검수
당시 dev DB 의 id 를 그대로 쓴다 — load_content_media 처럼 시퀀스 채번이 아니라
시드 번들이 만든 행이라 id 가 안정적이다. UPDATE 라 몇 번을 다시 실행해도 같다.

실행:
  uv run python -m scripts.set_audience_flags [--dry-run]
"""

from __future__ import annotations

import argparse

from sqlalchemy import create_engine, select, update

from app.config import get_settings
from app.models.character.character import Character
from app.models.gallery.gallery import Gallery
from app.models.shorts.shorts import Shorts

#: 통째로 성인 등급이 되는 캐릭터. 이름은 dev DB 표기 그대로.
ADULT_CHARACTERS = ["박세라", "한소민", "정다은"]

#: ADULT 에서 전체 이용가로 **되돌리는** 캐릭터. 잡이 멱등 UPDATE 로 매 배포
#: 덮어쓰므로, 목록에서 빼는 것만으로는 이미 ADULT 인 DB 가 돌아오지 않는다 —
#: 여기 적어야 잡이 ALL 로 되돌린다.
#: 서지안(2026-09-27): 전수 검수 보드에서 빨강 0·노랑 1·정상 39 — 통째 지정에
#: 근거가 없었다(다른 셋과 달리 지정 사유도 기록에 없음). 사용자 확인 후 복권.
RESTORED_CHARACTERS = ["서지안"]

#: 전체 이용가 캐릭터에서 항목만 성인 등급이 되는 것들 (검수 빨강).
#: 이서연: 탈의 셀피 게시글 98·83, 필라테스 쇼츠 75.
#: 이하은: 침대 게시글 100, 침대 쇼츠 86, 캐미솔 쇼츠 79.
ADULT_GALLERY_IDS = [98, 83, 100]
ADULT_SHORTS_IDS = [75, 86, 79]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="쓰지 않고 무엇을 할지 출력만 한다")
    args = parser.parse_args(argv)

    engine = create_engine(get_settings().database_url_sync, pool_pre_ping=True)
    with engine.begin() as conn:
        rows = conn.execute(
            select(Character.id, Character.name, Character.audience_rating).where(
                Character.name.in_(ADULT_CHARACTERS + RESTORED_CHARACTERS)
            )
        ).all()
        found = {name for _, name, _ in rows}
        for missing in set(ADULT_CHARACTERS) - found:
            # 이름이 어긋나면 조용히 넘어가지 않는다 — 가려야 할 캐릭터가 남는다.
            raise SystemExit(f"캐릭터를 찾지 못했다: {missing!r}")
        for missing in set(RESTORED_CHARACTERS) - found:
            # 복권 대상이 없는 환경(로컬 등)은 경고만 — 가릴 것이 남는 문제가 아니다.
            print(f"warn: 복권 대상 캐릭터 없음 — 건너뜀: {missing!r}")
        for cid, name, rating in rows:
            target = "ADULT" if name in ADULT_CHARACTERS else "ALL"
            print(f"character {cid} {name}: {rating} -> {target}")

        for label, model, ids in (
            ("gallery", Gallery, ADULT_GALLERY_IDS),
            ("shorts", Shorts, ADULT_SHORTS_IDS),
        ):
            existing = conn.execute(
                select(model.id, model.audience_rating).where(model.id.in_(ids))
            ).all()
            for missing in set(ids) - {i for i, _ in existing}:
                # 아이템은 캐릭터와 달리 배포 환경에 따라 없을 수 있다(로컬 등).
                # 경고만 남긴다 — dev 에는 전부 있다.
                print(f"warn: {label} {missing} 없음 — 건너뜀")
            for iid, rating in existing:
                print(f"{label} {iid}: {rating} -> ADULT")

        if args.dry_run:
            print("dry-run: 변경 없음")
            return 0

        conn.execute(
            update(Character)
            .where(Character.name.in_(ADULT_CHARACTERS))
            .values(audience_rating="ADULT")
        )
        conn.execute(
            update(Character)
            .where(Character.name.in_(RESTORED_CHARACTERS))
            .values(audience_rating="ALL")
        )
        conn.execute(
            update(Gallery)
            .where(Gallery.id.in_(ADULT_GALLERY_IDS))
            .values(audience_rating="ADULT")
        )
        conn.execute(
            update(Shorts)
            .where(Shorts.id.in_(ADULT_SHORTS_IDS))
            .values(audience_rating="ADULT")
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
