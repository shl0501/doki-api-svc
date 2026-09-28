"""캐릭터 대표 사진 지정을 DB에 반영한다 — 배포 잡(profile-photos)용.

App Store 1.1.4 대응의 **교체** 축이다. 성인 등급(set_audience_flags)은 게시글·쇼츠
에만 있는 컬럼이라 프로필 사진에는 걸 수 없고, 걸 수 있다 해도 가리면 캐릭터
첫인상이 비어 버린다. 검수 보드의 지침도 "프로필의 문제는 가리기가 아니라 교체"다.

프로필 사진은 캐릭터 목록·프로필·아바타에 모두 쓰인다 — 심사원이 앱을 열면 가장
먼저 보는 그림이라, 여기가 선정적이면 안의 콘텐츠를 아무리 가려도 소용이 없다.

자산은 **파일 키의 UUID 조각**으로 찾는다. media.id 는 환경마다 다를 수 있지만 키는
자산 자체에 붙어 있어 어느 환경에서나 같은 그림을 가리킨다. UPDATE 라 몇 번을 다시
실행해도 같다.

되돌리려면 아래 표에서 그 줄을 지우는 것이 아니라 **예전 키로 값을 바꾼다** —
이 잡은 표에 있는 것만 쓰고, 지운 줄은 더 이상 건드리지 않을 뿐이다
(set_audience_flags 의 RESTORED_* 와 같은 함정이다).

실행:
  uv run python -m scripts.set_profile_photos [--dry-run]
"""

from __future__ import annotations

import argparse

from sqlalchemy import create_engine, select, update

from app.config import get_settings
from app.models.character.character import Character
from app.models.character.character_media import CharacterMedia, ProfileUsage
from app.models.media.file_store import FileStore

#: 캐릭터 이름 -> 대표 사진으로 쓸 자산의 키 조각(경로의 UUID).
#:
#: 서지안(2026-09-28): 기존 대표 사진(cefcd60d…)은 가슴 중심 구도의 클로즈업이라
#: 검수 보드에서 노랑이었는데, 캐릭터가 ALL 로 복권되면서 그대로 목록 첫 화면에
#: 노출돼 있었다. 1.1.4 재리젝(Extended Review 경고 동반) 후 3단계 사진
#: (지하철·후드집업 전신, 보드 정상)으로 바꾼다. 같은 Media 를 단계 사진과 함께
#: 가리키므로 자산을 새로 올리지 않는다.
PROFILE_PHOTOS = {
    "서지안": "1679276ff5b24399bc4684c17d0f8f76",
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="쓰지 않고 무엇을 할지 출력만 한다")
    args = parser.parse_args(argv)

    engine = create_engine(get_settings().database_url_sync, pool_pre_ping=True)
    with engine.begin() as conn:
        for name, key_part in PROFILE_PHOTOS.items():
            character_id = conn.execute(
                select(Character.id).where(Character.name == name)
            ).scalar_one_or_none()
            if character_id is None:
                # 캐릭터가 없는 환경(로컬 등)은 경고만 — 가릴 것이 남는 문제가 아니다.
                print(f"warn: 캐릭터 없음 — 건너뜀: {name!r}")
                continue

            media_id = conn.execute(
                select(FileStore.media_id)
                .where(FileStore.key.contains(key_part))
                .limit(1)
            ).scalar_one_or_none()
            if media_id is None:
                # 캐릭터는 있는데 그림이 없다 = 이 환경의 자산이 어긋났다. 조용히
                # 넘기면 선정적인 예전 사진이 그대로 남는다.
                raise SystemExit(f"{name}: 자산을 찾지 못했다 — key 조각 {key_part!r}")

            current = conn.execute(
                select(CharacterMedia.media_id).where(
                    CharacterMedia.character_id == character_id,
                    CharacterMedia.usage_type == ProfileUsage.PROFILE_PHOTO,
                )
            ).scalars().all()
            if not current:
                raise SystemExit(
                    f"{name}(id={character_id}): profile_photo 행이 없다 — "
                    "바꿀 대상이 없으니 사진이 그대로 남는다"
                )
            if len(current) > 1:
                # 프로필 슬롯이 여럿이면 어느 것이 보일지는 content_order 가 정한다.
                # 전부 같은 그림으로 맞추면 어느 쪽이 뽑혀도 결과가 같다.
                print(f"warn: {name} profile_photo 행이 {len(current)}개 — 전부 같은 그림으로 맞춘다")

            print(f"character {character_id} {name}: profile_photo media {current} -> {media_id}")

            if args.dry_run:
                continue

            conn.execute(
                update(CharacterMedia)
                .where(
                    CharacterMedia.character_id == character_id,
                    CharacterMedia.usage_type == ProfileUsage.PROFILE_PHOTO,
                )
                .values(media_id=media_id)
            )

        if args.dry_run:
            print("dry-run: 변경 없음")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
