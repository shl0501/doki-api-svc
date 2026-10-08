"""캐릭터 프로필 영상(탐색 대표 영상·단계 미리보기 등)을 올리고 자리에 연결한다 — 배포 잡(character-media)용.

새 캐릭터의 탐색 영상·단계 영상을 dev 에 넣을 길이 없었다. 어드민(backoffice)은 배포되어 있지
않고 dev DB·버킷에는 직접 쓸 수 없다. 숏츠·대표 사진과 같은 방식으로 레포에 파일을 넣고
이 잡이 올린다.

파일: data/character_media_uploads/<캐릭터 id>-<md5>/original.mp4 (+ standard.mp4)
  → S3 api-svc/characters/<id>/profile/<md5>/<variant>.mp4 (내용 해시 키, 멱등)
사진 자리(stage_photo)는 original.png 또는 original.jpg 하나를 둔다.
  md5 는 사용자가 준 원본 파일의 해시다.
새 캐릭터는 <handle>-<md5> 폴더를 사용한다. DB에서 handle의 실제 id를 찾은 뒤
그 id로 S3 키를 만든다. 환경별 숫자 id를 저작 시점에 추측하지 않는다.
대표 사진(profile_photo)도 같은 이미지 적재 경로로 연결할 수 있다.

아래 ENTRIES 한 줄이 (캐릭터, 자리, 단계) 하나다. 그 자리에 행이 없으면 만들고, 있으면 이
그림을 가리키게 바꾼다. 여러 행이 있으면 전부 같은 그림으로 맞춘다(대표 사진 잡과 같은 규칙).
그 환경에 캐릭터나 단계가 없으면 건너뛴다. 되돌리려면 줄을 지우는 게 아니라 예전 키로 바꾼다.

실행:
  uv run python -m scripts.load_character_media [--dry-run]
"""

from __future__ import annotations

import argparse
from pathlib import Path

from sqlalchemy import create_engine, insert, select, update

from app.config import get_settings
from app.models.character.character import Character
from app.models.character.character_media import CharacterMedia, ProfileUsage
from app.models.character.character_stage import CharacterStage
from app.models.media.file_store import FileStore
from app.models.media.media import Media

UPLOAD_DIR = Path(__file__).resolve().parents[1] / "data" / "character_media_uploads"
#: 재생 화면이 고르는 순서대로. standard 는 탐색 카드가 가볍게 받는 압축본이다.
VARIANTS = ("original", "standard")

#: (캐릭터 이름, 자리, 단계 번호 또는 None, 업로드 폴더 이름)
ENTRIES: list[tuple[str, str, int | None, str]] = [
    # 남규리(구 윤채린, 2026-10-05): 팬사인회 장면. 사용자가 1단계 영상이자 대표 영상으로 지정했다.
    ("남규리", ProfileUsage.EXPLORE_VIDEO, None, "9-899ad235df9b3c43548149e0bef048b6"),
    ("남규리", ProfileUsage.STAGE_PREVIEW, 1, "9-899ad235df9b3c43548149e0bef048b6"),
    # 2026-10-05 사용자 지정: 2단계 프로필 영상.
    ("남규리", ProfileUsage.STAGE_PREVIEW, 2, "9-67757b74436c7a311c91fbb3f6ed1100"),
    # 2026-10-05 사용자 지정: 3단계 프로필 영상.
    ("남규리", ProfileUsage.STAGE_PREVIEW, 3, "9-b2a29095c1103a09bbb8fb88ae743c12"),
    # 2026-10-05 사용자 교체: 탐색(스와이프) 대표 영상. 6초 카페 장면들이다.
    ("이서연", ProfileUsage.EXPLORE_VIDEO, None, "2-d593f93d30323a5e6b6fbd5ac71b2b06"),
    ("이하은", ProfileUsage.EXPLORE_VIDEO, None, "5-7f0391b2c315834003ed7c8820ecfaba"),
    ("한소민", ProfileUsage.EXPLORE_VIDEO, None, "6-298ea3ce19c204c71beea6f8483333dc"),
    # 강하린(치어리더, 2026-10-06): 사용자가 1단계 사진이자 대표 사진으로 지정했다(대표 사진은
    # set_profile_photos). 폴더의 10 은 dev 에서 받을 id 다 — 찾기는 이름으로 한다.
    # 2026-10-06 사용자 교체: 1단계 사진만 응원석 난간 전신 사진으로(이전: 0741a466…, 그 전: 71842bfb…).
    ("강하린", ProfileUsage.STAGE_PHOTO, 1, "10-fdfc152ea4f4f5cca2c37fdb55cce8e1"),
    # 2026-10-06 사용자 지정: 2단계 사진 — 밤 경기장 관중석, 응원복 위 흰 셔츠.
    ("강하린", ProfileUsage.STAGE_PHOTO, 2, "10-73b9daf002daecd79175281b641037b4"),
    # 2026-10-06 사용자 지정: 3단계 사진 — 낮 경기, 3루 관중석 난간에 기댄 사복(분홍 가디건). 같은 날 수정본으로 교체(이전: d5b7fe0e…).
    ("강하린", ProfileUsage.STAGE_PHOTO, 3, "10-06b3bb2cf042671a08cb23b49d32db5e"),
    # 한지우(인포 알바, 2026-10-07): 사용자 지정 대표 사진과 단계별 대표 사진.
    ("한지우", ProfileUsage.PROFILE_PHOTO, None, "han-jiwoo-873cce1963af177fb7bf96efcc09f770"),
    ("한지우", ProfileUsage.STAGE_PHOTO, 1, "han-jiwoo-d4fbf93f4f354ee74b8626d3f05edabc"),
    ("한지우", ProfileUsage.STAGE_PHOTO, 2, "han-jiwoo-5e9541c49b9ff080a6adfc60512acf4c"),
    ("한지우", ProfileUsage.STAGE_PHOTO, 3, "han-jiwoo-252247017e5a921d5979959456fe8905"),
    # 사용자 지정 1단계 결과 영상. 오프닝 원본은 전용 슬롯 연결 전까지 별도로 보관한다.
    ("한지우", ProfileUsage.STAGE_FAIL, 1, "han-jiwoo-8db7b3d4f672a60d088c18e24177e34c"),
    ("한지우", ProfileUsage.STAGE_SUCCESS, 1, "han-jiwoo-11ac060f6c53e5ae02ae14e9670e24ce"),
    # 사용자 지정 2단계 성공·실패 영상. 원본 바이트와 음성을 보존한다.
    ("한지우", ProfileUsage.STAGE_SUCCESS, 2, "han-jiwoo-b990667df037696f0721b8daf6e8501d"),
    ("한지우", ProfileUsage.STAGE_FAIL, 2, "han-jiwoo-d5e8ddbe3be35c90bc9b099650a338d8"),
    # 2026-10-08 사용자 지정 사진으로 만든 1단계 프로필 영상(단계 미리보기, 6초).
    ("한지우", ProfileUsage.STAGE_PREVIEW, 1, "han-jiwoo-9d138292a0d86d84035e6a19a1c9cc24"),
    # 2026-10-06 사용자 지정: 1~3단계 프로필 영상(단계 미리보기).
    ("강하린", ProfileUsage.STAGE_PREVIEW, 1, "10-77e8c5a38e12d33358f04145d1bf516e"),
    ("강하린", ProfileUsage.STAGE_PREVIEW, 2, "10-a706be54639bf3578214f40bd36adfb8"),
    ("강하린", ProfileUsage.STAGE_PREVIEW, 3, "10-248c659b6d7365faf38270b162bc77b1"),
]


IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}


def _image_original(folder: str) -> Path | None:
    for ext in IMAGE_TYPES:
        path = UPLOAD_DIR / folder / f"original{ext}"
        if path.exists():
            return path
    return None


def upload(folder: str, *, dry_run: bool, character_id: int | None = None) -> dict[str, tuple[str, int]]:
    """폴더의 영상(또는 사진 한 장)을 올린다. 돌려주는 값: variant -> (S3 키, 바이트 수)."""
    from app.services.storage import s3

    folder_owner, digest = folder.rsplit("-", 1)
    if character_id is None:
        if not folder_owner.isdigit():
            raise ValueError(f"handle 폴더는 DB에서 찾은 character_id가 필요하다: {folder}")
        storage_owner = folder_owner
    else:
        storage_owner = str(character_id)
    files: dict[str, tuple[str, int]] = {}
    image = _image_original(folder)
    if image is not None:
        key = s3.service_key("characters", storage_owner, "profile", digest, f"original{image.suffix}")
        files["original"] = (key, image.stat().st_size)
        if not s3.exists(key):
            print(f"upload: {key} ({image.stat().st_size // 1024}KB)")
            if not dry_run:
                s3.put_bytes(key=key, content=image.read_bytes(), content_type=IMAGE_TYPES[image.suffix])
        return files
    for variant in VARIANTS:
        path = UPLOAD_DIR / folder / f"{variant}.mp4"
        key = s3.service_key("characters", storage_owner, "profile", digest, f"{variant}.mp4")
        if s3.exists(key):
            size = path.stat().st_size if path.exists() else 0
            files[variant] = (key, size)
            continue
        if not path.exists():
            if variant == "original":
                raise SystemExit(f"원본이 레포에도 S3 에도 없다: {path}")
            continue
        files[variant] = (key, path.stat().st_size)
        print(f"upload: {key} ({path.stat().st_size // 1024}KB)")
        if not dry_run:
            s3.put_bytes(key=key, content=path.read_bytes(), content_type="video/mp4")
    return files


def ensure_media(conn, files: dict[str, tuple[str, int]], *, dry_run: bool) -> int | None:
    original_key = files["original"][0]
    media_id = conn.execute(select(FileStore.media_id).where(FileStore.key == original_key)).scalar_one_or_none()
    if media_id is not None or dry_run:
        return media_id
    kind = "image" if original_key.rsplit(".", 1)[-1] in ("png", "jpg", "jpeg") else "video"
    media_id = conn.execute(insert(Media).values(media_type=kind, status="ready").returning(Media.id)).scalar_one()
    for variant, (key, size) in files.items():
        conn.execute(insert(FileStore).values(media_id=media_id, variant_type=variant, key=key, size_byte=size))
    return media_id


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="쓰지 않고 무엇을 할지 출력만 한다")
    args = parser.parse_args(argv)

    # 기존 숫자 폴더의 키와 업로드 경로는 유지한다. 새 handle 폴더는 실제 행을 찾은 뒤 올린다.
    uploaded = {
        folder: upload(folder, dry_run=args.dry_run)
        for folder in {e[3] for e in ENTRIES}
        if folder.rsplit("-", 1)[0].isdigit()
    }

    engine = create_engine(get_settings().database_url_sync, pool_pre_ping=True)
    with engine.begin() as conn:
        for name, usage, stage_no, folder in ENTRIES:
            folder_owner = folder.rsplit("-", 1)[0]
            identity = Character.name == name if folder_owner.isdigit() else Character.handle == folder_owner
            character_id = conn.execute(select(Character.id).where(identity)).scalar_one_or_none()
            if character_id is None:
                print(f"skip: 캐릭터 없음 — {name}")
                continue
            stage_id = None
            if stage_no is not None:
                stage_id = conn.execute(select(CharacterStage.id).where(
                    CharacterStage.character_id == character_id, CharacterStage.stage_no == stage_no
                )).scalar_one_or_none()
                if stage_id is None:
                    print(f"skip: {name} {stage_no}단계 없음")
                    continue
            if folder not in uploaded:
                uploaded[folder] = upload(folder, dry_run=args.dry_run, character_id=character_id)
            media_id = ensure_media(conn, uploaded[folder], dry_run=args.dry_run)
            where = [CharacterMedia.character_id == character_id, CharacterMedia.usage_type == usage]
            where.append(CharacterMedia.character_stage_id == stage_id if stage_id is not None
                         else CharacterMedia.character_stage_id.is_(None))
            current = conn.execute(select(CharacterMedia.media_id).where(*where)).scalars().all()
            print(f"character {character_id} {name} {usage}{f' s{stage_no}' if stage_no else ''}: {current or '없음'} -> {media_id or '(새 media)'}")
            if args.dry_run:
                continue
            if current:
                conn.execute(update(CharacterMedia).where(*where).values(media_id=media_id))
            else:
                conn.execute(insert(CharacterMedia).values(
                    character_id=character_id, media_id=media_id, usage_type=usage,
                    character_stage_id=stage_id, content_order=stage_no if stage_no is not None else 0,
                ))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
