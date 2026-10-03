"""성인 등급 지정을 DB에 반영한다 — 배포 잡(audience-flags)용.

App Store 재심사(1.1.4) 대응: 성인 콘텐츠는 웹 전용으로 돌리고, 앱(iOS·AND)과
비인증 회원에게는 보이지 않게 한다. 전수 검수(2026-09-26, 155장) 결과가 근거다.

- **캐릭터 단위**: 컨셉 자체가 선정적인 캐릭터는 통째로 ADULT — 박세라(클럽),
  한소민(침대·란제리), 정다은(수영장 비키니). 프로필·스테이지·쇼츠·갤러리·
  채팅·통화·상품이 전부 캐릭터 등급을 따라 잠긴다.
  서지안은 처음 목록에 있었으나 검수 근거가 없어 복권됐다(RESTORED_CHARACTERS).
- **항목 단위**: 전체 이용가로 남는 캐릭터의 성인용 몇 편만 ADULT — 이서연·이하은.

되돌릴 때는 캐릭터·항목 모두 **ADULT 목록에서 빼고 복원 목록(RESTORED_*)에 적는다**.
이 잡은 "목록에 없는 것을 ALL 로 맞추는" 동기화가 아니라 "목록에 있는 것만 찍는"
UPDATE 라, 빼기만 하면 이미 찍힌 DB 는 돌아오지 않는다. 앱 재심사는 필요 없다 —
등급은 서버가 보고 거르는 값이라 배포되는 순간 앱에 다시 보인다.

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

#: 전체 이용가 캐릭터에서 항목만 성인 등급이 되는 것들.
#:
#: 2026-09-26 검수 빨강(확실히 가릴 것):
#:   이서연 — 탈의 셀피 게시글 98·83, 필라테스 쇼츠 75.
#:   이하은 — 침대 게시글 100, 침대 쇼츠 86, 캐미솔 쇼츠 79.
#:
#: 2026-09-28 추가. 기준을 "조금이라도 위험하면 가린다"로 올려, 보드가 사장님
#: 판단으로 넘겨 둔 **노랑을 전부** 포함했다. 노랑은 미결정 상태로 계속 노출
#: 중이었다 — 남겨 두면 같은 구멍이 그대로 남는다.
#:   이서연 — 게시글 85, 쇼츠 60·62.
#:   이하은 — 게시글 106·82, 쇼츠 88.
#: 보드가 '정상'으로 봤지만 사장님이 실물을 보고 가리기로 한 것:
#:   이하은 — 쇼츠 87(카페 캐미솔), 쇼츠 83(브이넥).
#:
#: 통째 ADULT 인 캐릭터(박세라·정다은·한소민)의 빨강·노랑은 여기 적지 않는다 —
#: 캐릭터 등급이 이미 전부를 덮는다. 항목만 이중으로 찍을 이유가 없다.
#:
#: 주의: 게시글 83(이서연)과 쇼츠 83(이하은)은 다른 표의 다른 행이다. 번호가
#: 겹칠 뿐 서로 무관하니 한쪽을 지울 때 다른 쪽을 같이 지우지 않도록.
#:
#: 남은 노랑 둘(서지안 프로필, 이서연 스테이지3)은 **보고 나서 그대로 두기로 했다**
#: (2026-09-28). 이 컬럼은 게시글·쇼츠에만 있어 프로필·스테이지는 가릴 수가 없고,
#: 가리려면 사진 교체나 캐릭터 통째 ADULT 뿐인데 둘 다 캐릭터를 상하게 한다.
#: 내용도 실내·탈의 맥락이 아닌 평범한 상반신 사진이라 1.1.4 선에 닿지 않는다고 봤다.
#: 다시 꺼내지 말 것 — 서지안은 9/27 에 같은 이유로 한 번 복권된 건이다.
#:
#: 2026-10-04 추가. 숏츠에 뜨는 것과 갤러리에 뜨는 것은 같은 콘텐츠라는 규칙이 생겼다.
#: 같은 미디어의 등급도 양쪽이 같아야 한다 — 숏츠 87(이하은 카페 캐미솔)은 가려져 있는데
#: 같은 영상인 게시글 105 는 열려 있었다. 사장님이 105 를 가리라고 했다.
#: 앞으로 한쪽을 적을 때는 **같은 미디어의 반대쪽도 함께** 적는다.
ADULT_GALLERY_IDS = [98, 83, 100, 85, 106, 82, 105]
ADULT_SHORTS_IDS = [75, 86, 79, 87, 60, 62, 88, 83]

#: ADULT 에서 전체 이용가로 **되돌리는** 항목. 캐릭터의 RESTORED_CHARACTERS 와 같은
#: 이유로 필요하다 — 이 잡은 "목록에 없는 것은 ALL 로 맞춘다"가 아니라 "목록에 있는
#: 것만 ADULT 로 찍는다"라서, 위 목록에서 id 를 빼면 잡이 그 행을 더 이상 건드리지
#: 않을 뿐 이미 ADULT 인 DB 는 그대로 남는다. 여기 적어야 ALL 로 돌아온다.
#:
#: 되살릴 때는 위 ADULT_* 목록에서 빼고 여기에 적는다. 양쪽에 동시에 있으면
#: 아래 가드가 막는다 — 순서에 기대어 조용히 한쪽이 이기게 두지 않는다.
RESTORED_GALLERY_IDS: list[int] = []
RESTORED_SHORTS_IDS: list[int] = []


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="쓰지 않고 무엇을 할지 출력만 한다")
    args = parser.parse_args(argv)

    # 한 대상이 양쪽 목록에 동시에 있으면 무엇이 이길지 UPDATE 순서가 정한다 —
    # 눈으로는 안 보이는 규칙이다. 그 전에 멈춘다.
    for label, adult, restored in (
        ("character", ADULT_CHARACTERS, RESTORED_CHARACTERS),
        ("gallery", ADULT_GALLERY_IDS, RESTORED_GALLERY_IDS),
        ("shorts", ADULT_SHORTS_IDS, RESTORED_SHORTS_IDS),
    ):
        both = set(adult) & set(restored)
        if both:
            raise SystemExit(
                f"{label}: ADULT 목록과 복원 목록에 같이 있다 — 한쪽에서 빼라: {sorted(both)}"
            )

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

        for label, model, ids, target in (
            ("gallery", Gallery, ADULT_GALLERY_IDS, "ADULT"),
            ("shorts", Shorts, ADULT_SHORTS_IDS, "ADULT"),
            ("gallery", Gallery, RESTORED_GALLERY_IDS, "ALL"),
            ("shorts", Shorts, RESTORED_SHORTS_IDS, "ALL"),
        ):
            if not ids:
                continue
            existing = conn.execute(
                select(model.id, model.audience_rating).where(model.id.in_(ids))
            ).all()
            for missing in set(ids) - {i for i, _ in existing}:
                # 아이템은 캐릭터와 달리 배포 환경에 따라 없을 수 있다(로컬 등).
                # 경고만 남긴다 — dev 에는 전부 있다.
                print(f"warn: {label} {missing} 없음 — 건너뜀")
            for iid, rating in existing:
                print(f"{label} {iid}: {rating} -> {target}")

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
        # 되돌리기는 ADULT 로 찍은 뒤에 온다 — 캐릭터와 같은 순서다.
        # 빈 목록이면 `IN ()` 이 아무 행도 고르지 않으므로 그대로 두어도 안전하다.
        if RESTORED_GALLERY_IDS:
            conn.execute(
                update(Gallery)
                .where(Gallery.id.in_(RESTORED_GALLERY_IDS))
                .values(audience_rating="ALL")
            )
        if RESTORED_SHORTS_IDS:
            conn.execute(
                update(Shorts)
                .where(Shorts.id.in_(RESTORED_SHORTS_IDS))
                .values(audience_rating="ALL")
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
