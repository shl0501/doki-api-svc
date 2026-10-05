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

새 그림은 `data/profile_photo_uploads/<캐릭터 id>-<md5>.<확장자>` 에 넣는다. 이 잡이 먼저
`api-svc/characters/<id>/profile/<md5>/original.<확장자>` 로 S3 에 올리고(내용 해시 키, 멱등),
그 키의 media·file_store 가 없으면 만든 뒤 아래 표대로 가리킨다. 표의 키 조각은 그 md5 다.
대표 사진 행이 아직 없는 캐릭터(새로 등록한 캐릭터)는 행을 새로 만든다.

실행:
  uv run python -m scripts.set_profile_photos [--dry-run]
"""

from __future__ import annotations

import argparse
from pathlib import Path

from sqlalchemy import create_engine, insert, select, update

from app.config import get_settings
from app.models.character.character import Character
from app.models.character.character_media import CharacterMedia, ProfileUsage
from app.models.media.file_store import FileStore
from app.models.media.media import Media

UPLOAD_DIR = Path(__file__).resolve().parents[1] / "data" / "profile_photo_uploads"
CONTENT_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}

#: 캐릭터 이름 -> 대표 사진으로 쓸 자산의 키 조각(경로의 UUID).
#:
#: 서지안(2026-09-28): 기존 대표 사진(cefcd60d…)은 가슴 중심 구도의 클로즈업이라
#: 검수 보드에서 노랑이었는데, 캐릭터가 ALL 로 복권되면서 그대로 목록 첫 화면에
#: 노출돼 있었다. 1.1.4 재리젝(Extended Review 경고 동반) 후 3단계 사진
#: (지하철·후드집업 전신, 보드 정상)으로 바꾼다. 같은 Media 를 단계 사진과 함께
#: 가리키므로 자산을 새로 올리지 않는다.
PROFILE_PHOTOS = {
    "서지안": "1679276ff5b24399bc4684c17d0f8f76",
    # 남규리(구 윤채린, 2026-10-04): 첫 대표 사진. 사용자가 지정한 무대 의상 상반신 사진이다.
    # 캐릭터는 아직 비공개(is_active=false)라 목록에는 켤 때 함께 나온다.
    # 2026-10-05 사용자 교체: 팬사인회 테이블의 정사각형 사진(이전: 77c295ba… 무대 의상).
    "남규리": "6ee7a3f6a8e01fec61f0e3f0ae245212",
    # 강하린(치어리더, 2026-10-06): 사용자가 지정한 대표 사진 — 홈구장 응원석의 치어리더 의상.
    # 1단계 사진(stage_photo)으로도 쓴다(load_character_media). 캐릭터는 아직 비공개다.
    "강하린": "71842bfb930271840069ac447d64bea2",
}


def upload_new_photos(*, dry_run: bool) -> dict[str, tuple[str, int]]:
    """새 그림을 S3 에 올린다. 돌려주는 값: md5 -> (S3 키, 바이트 수)."""
    from app.services.storage import s3

    uploaded: dict[str, tuple[str, int]] = {}
    if not UPLOAD_DIR.is_dir():
        return uploaded
    for path in sorted(UPLOAD_DIR.iterdir()):
        content_type = CONTENT_TYPES.get(path.suffix.lower())
        if content_type is None:
            continue
        character_id, digest = path.stem.split("-", 1)
        key = s3.service_key("characters", character_id, "profile", digest, f"original{path.suffix.lower()}")
        uploaded[digest] = (key, path.stat().st_size)
        if s3.exists(key):
            print(f"skip upload(이미 있음): {key}")
            continue
        print(f"upload: {key} ({path.stat().st_size // 1024}KB)")
        if not dry_run:
            s3.put_bytes(key=key, content=path.read_bytes(), content_type=content_type)
    return uploaded


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="쓰지 않고 무엇을 할지 출력만 한다")
    args = parser.parse_args(argv)

    uploaded = upload_new_photos(dry_run=args.dry_run)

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
            if media_id is None and key_part in uploaded:
                # 이 잡이 방금(또는 예전에) 올린 새 그림. 행이 없으면 만든다.
                key, size = uploaded[key_part]
                print(f"{name}: 새 그림 등록 {key}")
                if args.dry_run:
                    continue
                media_id = conn.execute(
                    insert(Media).values(media_type="image", status="ready").returning(Media.id)
                ).scalar_one()
                conn.execute(insert(FileStore).values(
                    media_id=media_id, variant_type="original", key=key, size_byte=size
                ))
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
                # 새로 등록한 캐릭터라 대표 사진 자리가 아직 없다. 하나 만든다.
                print(f"character {character_id} {name}: profile_photo 행 생성 -> media {media_id}")
                if not args.dry_run:
                    conn.execute(insert(CharacterMedia).values(
                        character_id=character_id, media_id=media_id,
                        usage_type=ProfileUsage.PROFILE_PHOTO, content_order=0,
                    ))
                continue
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
