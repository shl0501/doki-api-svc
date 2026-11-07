"""캐릭터 대표 사진 지정을 DB에 반영한다 — 배포 잡(profile-photos)용.

App Store 1.1.4 대응의 **교체** 축이다. 성인 등급(set_audience_flags)은 게시글·쇼츠
에만 있는 컬럼이라 프로필 사진에는 걸 수 없고, 걸 수 있다 해도 가리면 캐릭터
첫인상이 비어 버린다. 검수 보드의 지침도 "프로필의 문제는 가리기가 아니라 교체"다.

프로필 사진은 캐릭터 목록·프로필·아바타에 모두 쓰인다 — 심사원이 앱을 열면 가장
먼저 보는 그림이라, 여기가 선정적이면 안의 콘텐츠를 아무리 가려도 소용이 없다.

그림은 **원천 이름의 UUID·md5 조각**으로 찾는다. media.id 는 환경마다 다를 수 있지만
원천 이름(`file_store.source_ref`)은 그림 자체에 붙어 있어 어느 환경에서나 같은 그림을
가리킨다. 저장 키는 무작위라 조각을 담지 않는다(ADR-0032). 몇 번을 다시 실행해도 같다.

대표 사진은 **자기 미디어를 따로 갖는다.** 누구에게나 보이는 그림이라 공개 등급(`api-svc/public/`)
인데, 미디어 하나는 자산 폴더 하나이고 폴더 하나는 등급 하나다 — 단계 사진(보호 등급)의
미디어를 함께 가리킬 수 없다. 그래서 표가 가리키는 그림의 공개 사본을 새 자산에 올리고 그
미디어를 가리킨다. 사본의 원천 이름은 원본의 원천 이름 뒤에 `#profile_photo` 를 붙인 것이다
(`placement.scoped_ref`). 그 이름의 행이 있으면 다시 올리지 않는다.

되돌리려면 아래 표에서 그 줄을 지우는 것이 아니라 **예전 키로 값을 바꾼다** —
이 잡은 표에 있는 것만 쓰고, 지운 줄은 더 이상 건드리지 않을 뿐이다
(set_audience_flags 의 RESTORED_* 와 같은 함정이다).

새 그림은 `data/profile_photo_uploads/<캐릭터 id>-<md5>.<확장자>` 에 넣는다. 원천 이름은
`api-svc/characters/<id>/profile/<md5>/original.<확장자>`(옛 구조의 키와 같은 문자열)이고 표의
조각은 그 md5 다. 레포에 파일이 없는 조각(서지안 — 단계 사진으로 이미 있는 그림)은 그 조각을
가진 원본 행을 찾아 S3 에서 읽어 사본을 만든다.
대표 사진 행이 아직 없는 캐릭터(새로 등록한 캐릭터)는 행을 새로 만든다.

실행:
  uv run python -m scripts.set_profile_photos [--dry-run]
"""

from __future__ import annotations

import argparse
from pathlib import Path

from sqlalchemy import create_engine, func, insert, select, update

from app.clients import build_s3_client
from app.config import get_settings
from app.models.character.character import Character
from app.models.character.character_media import CharacterMedia, ProfileUsage
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.services.storage import placement

UPLOAD_DIR = Path(__file__).resolve().parents[1] / "data" / "profile_photo_uploads"
CONTENT_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}

KIND = "profile_photo"
#: 공개 사본의 원천 이름 끝에 붙는 표시. 사본과 그 원본을 가르는 데 쓴다.
COPY_MARK = placement.scoped_ref("", KIND)

#: 캐릭터 이름 -> 대표 사진으로 쓸 그림의 원천 이름 조각(UUID 또는 md5).
#:
#: 서지안(2026-09-28): 기존 대표 사진(cefcd60d…)은 가슴 중심 구도의 클로즈업이라
#: 검수 보드에서 노랑이었는데, 캐릭터가 ALL 로 복권되면서 그대로 목록 첫 화면에
#: 노출돼 있었다. 1.1.4 재리젝(Extended Review 경고 동반) 후 3단계 사진
#: (지하철·후드집업 전신, 보드 정상)으로 바꾼다. 레포에 파일이 없어 단계 사진의 원본을
#: 읽어 공개 사본을 만든다.
PROFILE_PHOTOS = {
    "서지안": "1679276ff5b24399bc4684c17d0f8f76",
    # 남규리(구 윤채린, 2026-10-04): 첫 대표 사진. 사용자가 지정한 무대 의상 상반신 사진이다.
    # 캐릭터는 아직 비공개(is_active=false)라 목록에는 켤 때 함께 나온다.
    # 2026-10-05 사용자 교체: 팬사인회 테이블의 정사각형 사진(이전: 77c295ba… 무대 의상).
    "남규리": "6ee7a3f6a8e01fec61f0e3f0ae245212",
    # 강하린(치어리더, 2026-10-06): 사용자가 지정한 대표 사진 — 홈구장 응원석의 치어리더 의상.
    # 1단계 사진(stage_photo)으로도 쓴다(load_character_media). 캐릭터는 아직 비공개다.
    "강하린": "71842bfb930271840069ac447d64bea2",
    # 2026-11-06 새로 등록하는 남자 3명(data/characters)의 첫 대표 사진. 얼굴 가운데 정사각형으로
    # 자른 프로필 사진이다. 파일 이름 앞의 0 은 아직 id 가 없어서다 — 찾기는 이름으로 한다.
    "서도하": "72a8a31b733706315a2add74e32deb56",
    "백이준": "6e0161fa92906249fd082a9000058f06",
    "권태윤": "0e5c9509aafd00145ab33b629256bd5d",
    # 같은 날 등록하는 애니 2명(이름은 사용자가 정한 가칭). 사용자가 준 세로 그림 그대로다.
    "차유건": "9416300e190c3320bc96fd3f8a68e29b",
    "윤채이": "b4b689cf9bc67d50811cdb8355c22fa0",
}


def local_photos() -> dict[str, tuple[str, Path]]:
    """레포에 넣어 둔 새 그림. 돌려주는 값: md5 -> (원천 이름, 파일)."""
    photos: dict[str, tuple[str, Path]] = {}
    if not UPLOAD_DIR.is_dir():
        return photos
    for path in sorted(UPLOAD_DIR.iterdir()):
        if path.suffix.lower() not in CONTENT_TYPES:
            continue
        character_id, digest = path.stem.split("-", 1)
        photos[digest] = (f"api-svc/characters/{character_id}/profile/{digest}/original{path.suffix.lower()}", path)
    return photos


def ensure_profile_media(conn, name: str, character_id: int, key_part: str,
                         local: dict[str, tuple[str, Path]], *, dry_run: bool,
                         s3_client) -> int | None:
    """이 그림의 공개 사본 미디어를 찾거나, 없으면 올리고 만든다. dry-run 에서 아직 없으면 None."""
    from app.services.storage import s3

    media_id = conn.execute(
        select(FileStore.media_id)
        .where(FileStore.source_ref.contains(key_part), FileStore.source_ref.endswith(COPY_MARK))
        .limit(1)
    ).scalar_one_or_none()
    if media_id is not None:
        return media_id

    if key_part in local:
        base_ref, path = local[key_part]
        body: Path | bytes = path
        ext = path.suffix.lower()
    else:
        # 다른 자리(단계 사진 등)에 이미 있는 그림. 그 미디어를 가리키지 않고 원본을 읽어 온다.
        # 시드로 들어온 행은 원천 이름이 비어 있고 키가 옛 구조 그대로다 — 그때는 키가 이름이다.
        source_name = func.coalesce(FileStore.source_ref, FileStore.key)
        source = conn.execute(
            select(FileStore.key, source_name.label("source_ref"))
            .where(source_name.contains(key_part), FileStore.variant_type == "original",
                   ~source_name.endswith(COPY_MARK))
            .limit(1)
        ).first()
        if source is None:
            # 캐릭터는 있는데 그림이 없다 = 이 환경의 자산이 어긋났다. 조용히
            # 넘기면 선정적인 예전 사진이 그대로 남는다.
            raise SystemExit(f"{name}: 자산을 찾지 못했다 — 원천 이름 조각 {key_part!r}")
        base_ref = source.source_ref
        ext = "." + source.key.rsplit(".", 1)[-1].lower()
        if ext not in CONTENT_TYPES:
            raise SystemExit(f"{name}: 그림 파일이 아니다 — {source.source_ref}")
        body = b"" if dry_run else s3.get_bytes(s3_client, source.key)

    print(f"{name}: 대표 사진용 공개 사본 등록 ← {base_ref}")
    stored = placement.upload_asset(
        character_id, KIND,
        [placement.SourceFile("original", ext, placement.scoped_ref(base_ref, KIND), CONTENT_TYPES[ext], body)],
        s3_client=s3_client,
        dry_run=dry_run,
    )
    if dry_run:
        return None
    media_id = conn.execute(
        insert(Media).values(media_type="image", status="ready").returning(Media.id)
    ).scalar_one()
    conn.execute(insert(FileStore).values(media_id=media_id, **stored[0]))
    return media_id


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="쓰지 않고 무엇을 할지 출력만 한다")
    args = parser.parse_args(argv)

    local = local_photos()

    engine = create_engine(get_settings().database_url_sync, pool_pre_ping=True)
    # 진입점이 외부 클라이언트를 만든다(ADR-0035 X3).
    s3_client = build_s3_client(get_settings())
    with engine.begin() as conn:
        for name, key_part in PROFILE_PHOTOS.items():
            character_id = conn.execute(
                select(Character.id).where(Character.name == name)
            ).scalar_one_or_none()
            if character_id is None:
                # 캐릭터가 없는 환경(로컬 등)은 경고만 — 가릴 것이 남는 문제가 아니다.
                print(f"warn: 캐릭터 없음 — 건너뜀: {name!r}")
                continue

            media_id = ensure_profile_media(
                conn, name, character_id, key_part, local, dry_run=args.dry_run,
                s3_client=s3_client,
            )

            current = conn.execute(
                select(CharacterMedia.media_id).where(
                    CharacterMedia.character_id == character_id,
                    CharacterMedia.usage_type == ProfileUsage.PROFILE_PHOTO,
                )
            ).scalars().all()
            if not current:
                # 새로 등록한 캐릭터라 대표 사진 자리가 아직 없다. 하나 만든다.
                print(f"character {character_id} {name}: profile_photo 행 생성 -> media {media_id or '(새 media)'}")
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

            print(f"character {character_id} {name}: profile_photo media {current} -> {media_id or '(새 media)'}")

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
