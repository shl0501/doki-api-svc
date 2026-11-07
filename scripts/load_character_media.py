"""캐릭터 프로필 영상(탐색 대표 영상·단계 미리보기 등)을 올리고 자리에 연결한다 — 배포 잡(character-media)용.

새 캐릭터의 탐색 영상·단계 영상을 dev 에 넣을 길이 없었다. 어드민(backoffice)은 배포되어 있지
않고 dev DB·버킷에는 직접 쓸 수 없다. 숏츠·대표 사진과 같은 방식으로 레포에 파일을 넣고
이 잡이 올린다.

파일: data/character_media_uploads/<캐릭터 id>-<md5>/original.mp4 (+ standard.mp4)
  → 새 자산 자리 하나(`storage.keys`, 무작위)에 변형별로 올린다.
사진 자리(stage_photo)는 original.png 또는 original.jpg 하나를 둔다.
  md5 는 사용자가 준 원본 파일의 해시다.
새 캐릭터는 <handle>-<md5> 폴더를 사용한다. DB에서 handle의 실제 id를 찾은 뒤
그 id로 원천 이름과 자리를 만든다. 환경별 숫자 id를 저작 시점에 추측하지 않는다.
대표 사진(profile_photo)도 같은 이미지 적재 경로로 연결할 수 있다.

"이미 올렸나"는 원본의 원천 이름(`file_store.source_ref`)으로 판별한다(`storage.placement`).
원천 이름은 `api-svc/characters/<id>/profile/<md5>/<variant>.<확장자>` — 옛 구조에서 키로 쓰던
문자열 그대로라 예전에 올린 것은 다시 올리지 않는다. 그 이름의 행이 있으면 레포에서 파일을
지운 뒤에도 통과한다. 대표 사진만 공개 등급이라 자기 미디어를 따로 갖는다 — 같은 폴더를 단계
사진으로도 써도 둘이 한 미디어로 합쳐지지 않는다(`placement.scoped_ref`).

아래 ENTRIES 한 줄이 (캐릭터, 자리, 단계) 하나다. 그 자리에 행이 없으면 만들고, 있으면 이
그림을 가리키게 바꾼다. 여러 행이 있으면 전부 같은 그림으로 맞춘다(대표 사진 잡과 같은 규칙).
그 환경에 캐릭터나 단계가 없으면 건너뛴다(올리지도 않는다). 되돌리려면 줄을 지우는 게 아니라 예전 키로 바꾼다.

끝으로 축소본이 없는 대표 사진의 `thumb` 변형을 만든다(`scripts.build_profile_thumbs`). 대표 사진을
얹는 잡(profile-photos·이 잡) 뒤여야 하므로 여기 붙였다. 실패해도 이 잡은 성공으로 끝난다.

실행:
  uv run python -m scripts.load_character_media [--dry-run]
"""

from __future__ import annotations

import argparse
from pathlib import Path

from sqlalchemy import create_engine, insert, select, update

from app.clients import build_s3_client
from app.config import get_settings
from app.models.character.character import Character
from app.models.character.character_media import CharacterMedia, ProfileUsage
from app.models.character.character_stage import CharacterStage
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.services.storage import placement

UPLOAD_DIR = Path(__file__).resolve().parents[1] / "data" / "character_media_uploads"
#: 재생 화면이 고르는 순서대로. standard 는 탐색 카드가 가볍게 받는 압축본이다.
VARIANTS = ("original", "standard")

#: (캐릭터 이름, 자리, 단계 번호 또는 None, 업로드 폴더 이름)
ENTRIES: list[tuple[str, str, int | None, str]] = [
    # 2026-10-14 사용자 지정 대표 프로필 사진(카페 카운터, 정사각). 예전 값: jung-daon-18dc46d202f06659fc85539c5bfbc35f
    ("정다온", ProfileUsage.PROFILE_PHOTO, None, "jung-daon-e683bbe830762ed2da379911ab9841c0"),
    ("정다온", ProfileUsage.STAGE_PHOTO, 1, "jung-daon-18dc46d202f06659fc85539c5bfbc35f"),
    # 2026-10-14 사용자 지정: 2단계 공원 벤치, 3단계 한강 노을 사진으로 교체. 통화 영상 참조와 같은 사진이다.
    ("정다온", ProfileUsage.STAGE_PHOTO, 2, "jung-daon-4b564a29bca55ea7d6bed722bf6d1f0b"),
    ("정다온", ProfileUsage.STAGE_PHOTO, 3, "jung-daon-0df105396eb189aafb22bcc14eb747e9"),
    ("정다온", ProfileUsage.EXPLORE_VIDEO, None, "jung-daon-ef74b6bbc2c50fb6de2e5c8eb8b9a9c6"),
    ("정다온", ProfileUsage.STAGE_PREVIEW, 1, "jung-daon-ef74b6bbc2c50fb6de2e5c8eb8b9a9c6"),
    # 2026-10-14: 2·3단계 사진으로 만든 단계 미리보기(6초).
    ("정다온", ProfileUsage.STAGE_PREVIEW, 2, "jung-daon-0757c81e0b260b582a81a77ffad2c731"),
    ("정다온", ProfileUsage.STAGE_PREVIEW, 3, "jung-daon-43dab228267c2bea7d0a8af9000090d9"),
    # 2026-10-14 사용자 지정: 1~3단계 미션 결말 영상(성공·실패, 6초). 단계 사진에서 만든 코믹 연출.
    ("정다온", ProfileUsage.STAGE_SUCCESS, 1, "jung-daon-b7fe22658db86f2c3ca8b17f8ec8e4c8"),
    ("정다온", ProfileUsage.STAGE_FAIL, 1, "jung-daon-c9cd7ded9324e9718d15eef3416afe56"),
    ("정다온", ProfileUsage.STAGE_SUCCESS, 2, "jung-daon-68fa8241b8201ecf9ffb08038ea3bcfe"),
    ("정다온", ProfileUsage.STAGE_FAIL, 2, "jung-daon-05618e9f2a2b20a3ae2c275ad89918bd"),
    ("정다온", ProfileUsage.STAGE_SUCCESS, 3, "jung-daon-8018ae41ad995a4a54534e7c2c88a41b"),
    ("정다온", ProfileUsage.STAGE_FAIL, 3, "jung-daon-1851d809f0705e2b41291ea6024ad823"),
    # 윤서린(간호사): 사용자가 지정한 대표 프로필 사진, 원본 PNG를 보존한다.
    ("윤서린", ProfileUsage.PROFILE_PHOTO, None, "yoon-seorin-e663a82e133b3cb8143208ac6dd505d5"),
    # 2026-10-10 사용자 지정 1단계 사진으로 만든 1단계 프로필 영상(단계 미리보기, 6초).
    ("윤서린", ProfileUsage.STAGE_PREVIEW, 1, "yoon-seorin-14b6f509f76c3e0db58ac8da28c8b2f0"),
    ("윤서린", ProfileUsage.STAGE_PREVIEW, 2, "yoon-seorin-b4af44e91dff57a206283332c92a03b5"),
    ("윤서린", ProfileUsage.STAGE_PREVIEW, 3, "yoon-seorin-83bca35b242a577586c3f75e01ae5cf8"),
    # 남규리(구 윤채린, 2026-10-05): 팬사인회 장면. 사용자가 1단계 영상이자 대표 영상으로 지정했다.
    ("남규리", ProfileUsage.EXPLORE_VIDEO, None, "9-899ad235df9b3c43548149e0bef048b6"),
    ("남규리", ProfileUsage.STAGE_PREVIEW, 1, "9-899ad235df9b3c43548149e0bef048b6"),
    # 2026-10-05 사용자 지정: 2단계 프로필 영상.
    ("남규리", ProfileUsage.STAGE_PREVIEW, 2, "9-67757b74436c7a311c91fbb3f6ed1100"),
    # 2026-10-05 사용자 지정: 3단계 프로필 영상.
    ("남규리", ProfileUsage.STAGE_PREVIEW, 3, "9-b2a29095c1103a09bbb8fb88ae743c12"),
    # 2026-10-12 사용자 지정: 1~3단계 미션 결말 영상(성공·실패, 6초). Grok 로 단계 사진에서 만든 코믹 연출.
    ("남규리", ProfileUsage.STAGE_SUCCESS, 1, "yoon-chaerin-986624833134872be235a897d44f6ba1"),
    ("남규리", ProfileUsage.STAGE_FAIL, 1, "yoon-chaerin-11c198d3ac71ab407fc369daee294c31"),
    ("남규리", ProfileUsage.STAGE_SUCCESS, 2, "yoon-chaerin-d08b3f401a34edfd4335ce901b0effb3"),
    ("남규리", ProfileUsage.STAGE_FAIL, 2, "yoon-chaerin-230752508b69e21dbd50e0f38e71382f"),
    ("남규리", ProfileUsage.STAGE_SUCCESS, 3, "yoon-chaerin-7fbae0b28b8467a2b603c8587539211a"),
    ("남규리", ProfileUsage.STAGE_FAIL, 3, "yoon-chaerin-ab9839ebd5177ed6d46dac7c93243d6d"),
    # 2026-10-12 사용자 지정: 1~3단계 대표 사진 — 통화 영상 참조로 쓴 단계별 미소 사진.
    ("남규리", ProfileUsage.STAGE_PHOTO, 1, "yoon-chaerin-1cc63f37701a59cd1514efc4a789b43b"),
    ("남규리", ProfileUsage.STAGE_PHOTO, 2, "yoon-chaerin-6323bb544413261862d6211283665de9"),
    ("남규리", ProfileUsage.STAGE_PHOTO, 3, "yoon-chaerin-2ce0980256248c5479ec40df87692157"),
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
    # 2026-10-12: 2단계 프로필 영상(스트레칭 존, 10/8 생성분). 통화 영상 2단계 세트와 함께 올린다.
    ("한지우", ProfileUsage.STAGE_PREVIEW, 2, "han-jiwoo-a681dd40cb7c03c6e6f9900dc0d87416"),
    ("한지우", ProfileUsage.STAGE_PREVIEW, 3, "han-jiwoo-fe29c5d7c147c8be33d02b5ba4b5c896"),
    # 2026-10-06 사용자 지정: 1~3단계 프로필 영상(단계 미리보기).
    ("강하린", ProfileUsage.STAGE_PREVIEW, 1, "10-77e8c5a38e12d33358f04145d1bf516e"),
    ("강하린", ProfileUsage.STAGE_PREVIEW, 2, "10-a706be54639bf3578214f40bd36adfb8"),
    ("강하린", ProfileUsage.STAGE_PREVIEW, 3, "10-248c659b6d7365faf38270b162bc77b1"),
    # 2026-10-12 사용자 지정: 윤서린 1~3단계 미션 결말 영상(성공·실패, 6초). Grok 로 단계 사진에서 만든 연출.
    ("윤서린", ProfileUsage.STAGE_SUCCESS, 1, "yoon-seorin-e30c2b9b55bc444db08463e2d009671d"),
    ("윤서린", ProfileUsage.STAGE_FAIL, 1, "yoon-seorin-e4d857efc71a99f4969947435d9b0c82"),
    ("윤서린", ProfileUsage.STAGE_SUCCESS, 2, "yoon-seorin-c34d550f8d3a8afb33aa2a1c7dba39df"),
    ("윤서린", ProfileUsage.STAGE_FAIL, 2, "yoon-seorin-7e098960fb096f10d55212a91598d26e"),
    ("윤서린", ProfileUsage.STAGE_SUCCESS, 3, "yoon-seorin-b877a21b81417e10e7dfdc040a4eb107"),
    ("윤서린", ProfileUsage.STAGE_FAIL, 3, "yoon-seorin-50bfa97b34a553325f719ed8ce0a96d3"),
    # 2026-10-12 사용자 지정: 강하린 1~3단계 미션 결말 영상(성공·실패, 6초). Grok 로 단계 사진에서 만든 연출.
    ("강하린", ProfileUsage.STAGE_SUCCESS, 1, "kang-harin-6672e9db4ff8c5b03d83d703399caabe"),
    ("강하린", ProfileUsage.STAGE_FAIL, 1, "kang-harin-1c07c82bdaa5d48a72315eb8cafa8d78"),
    ("강하린", ProfileUsage.STAGE_SUCCESS, 2, "kang-harin-4c1f7795ce0e42a12769144b753cf081"),
    ("강하린", ProfileUsage.STAGE_FAIL, 2, "kang-harin-4ca78259e2874be349352234896cdeac"),
    ("강하린", ProfileUsage.STAGE_SUCCESS, 3, "kang-harin-164f254d4a89bc161be03bd4d4fe341e"),
    ("강하린", ProfileUsage.STAGE_FAIL, 3, "kang-harin-cb30ab530c83c1966c53022f3a428482"),
    # 2026-10-12 사용자 지정: 한지우 3단계 미션 결말 영상(성공·실패, 6초).
    ("한지우", ProfileUsage.STAGE_SUCCESS, 3, "han-jiwoo-5f0676aea309f28ebc95a1cccea59179"),
    ("한지우", ProfileUsage.STAGE_FAIL, 3, "han-jiwoo-426e4c7c36d59bd8a7f98b172eca65ea"),
    # 2026-10-12 사용자 지정: 탐색(스와이프) 대표 영상 — 1단계 미리보기와 같은 영상을 건다(규리와 같은 방식).
    ("강하린", ProfileUsage.EXPLORE_VIDEO, None, "10-77e8c5a38e12d33358f04145d1bf516e"),
    ("한지우", ProfileUsage.EXPLORE_VIDEO, None, "han-jiwoo-9d138292a0d86d84035e6a19a1c9cc24"),
    ("윤서린", ProfileUsage.EXPLORE_VIDEO, None, "yoon-seorin-14b6f509f76c3e0db58ac8da28c8b2f0"),
    # 2026-10-12 사용자 지정: 윤서린 1~3단계 대표 사진 — 통화 영상 참조로 쓴 단계별 사진.
    ("윤서린", ProfileUsage.STAGE_PHOTO, 1, "yoon-seorin-2f0baba0cf72914260f2403d840a3e02"),
    ("윤서린", ProfileUsage.STAGE_PHOTO, 2, "yoon-seorin-db9767149967ec7b2912083871bfce37"),
    ("윤서린", ProfileUsage.STAGE_PHOTO, 3, "yoon-seorin-1006528c62fb91ebb13492aac11ea6d7"),
    # 2026-10-15 사용자 지정: 서지안 대표 프로필 사진을 1단계 통화 영상 참조 사진으로 교체(9:16).
    # 예전 값: seo-jian-dcef52d83bb5f75cbe2792314828f57c (연습실 거울 셀카)
    ("서지안", ProfileUsage.PROFILE_PHOTO, None, "seo-jian-286d83a8d83c8c3ac2f60d334f667626"),
    # 2026-10-15: 옆집 배우 지망생 컨셉 1단계 미리보기(6초). 1단계 통화 영상과 같은 참조 사진.
    ("서지안", ProfileUsage.STAGE_PREVIEW, 1, "seo-jian-b0e20edbd6386557ed9c6b3f77a3c998"),
    # 2026-10-15 사용자 지정: 1단계 미션 결말 영상(6초). 성공=대본을 던져 흩날리며 웃기, 실패=주저앉아 우는 연기.
    ("서지안", ProfileUsage.STAGE_SUCCESS, 1, "seo-jian-3ac1004f0d962d01e8f4c62d87acbd0b"),
    ("서지안", ProfileUsage.STAGE_FAIL, 1, "seo-jian-d9b72705b4ddecf0fd5f8cff7dc46750"),
    # 2026-10-16: 프로필 영상과 1단계 사진이 예전 얼굴(크림 가디건 셀카 · 안경 흰 원피스)로 남아 있었다.
    # 1단계 미리보기 영상과 대표 사진(1단계 통화 영상 참조 사진)으로 맞춘다.
    ("서지안", ProfileUsage.EXPLORE_VIDEO, None, "seo-jian-b0e20edbd6386557ed9c6b3f77a3c998"),
    ("서지안", ProfileUsage.STAGE_PHOTO, 1, "seo-jian-286d83a8d83c8c3ac2f60d334f667626"),
]


IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}

#: 자리 -> 자산 종류. 등급은 종류가 정한다(`storage.keys`) — 대표 사진만 공개, 나머지는 보호다.
KINDS = {
    ProfileUsage.PROFILE_PHOTO: "profile_photo",
    ProfileUsage.STAGE_PHOTO: "stage_photo",
    ProfileUsage.EXPLORE_VIDEO: "profile_video",
}


def _image_original(folder: str) -> Path | None:
    for ext in IMAGE_TYPES:
        path = UPLOAD_DIR / folder / f"original{ext}"
        if path.exists():
            return path
    return None


def source_files(folder: str, *, character_id: int, kind: str) -> tuple[str, list[placement.SourceFile]]:
    """(원본의 원천 이름, 레포에 있는 파일들 — 사진 한 장 또는 영상 변형들)."""
    folder_owner, digest = folder.rsplit("-", 1)
    # 숫자 폴더의 원천 이름은 폴더에 적힌 번호를 쓴다(예전 키가 그랬다). handle 폴더는 실제 id.
    owner = folder_owner if folder_owner.isdigit() else str(character_id)

    def ref(name: str) -> str:
        return placement.scoped_ref(f"api-svc/characters/{owner}/profile/{digest}/{name}", kind)

    image = _image_original(folder)
    if image is not None:
        name = f"original{image.suffix}"
        return ref(name), [placement.SourceFile("original", image.suffix, ref(name), IMAGE_TYPES[image.suffix], image)]
    files = [
        placement.SourceFile(variant, "mp4", ref(f"{variant}.mp4"), "video/mp4", path)
        for variant in VARIANTS
        if (path := UPLOAD_DIR / folder / f"{variant}.mp4").exists()
    ]
    return ref("original.mp4"), files


def ensure_media(
    conn, folder: str, *, character_id: int, kind: str, dry_run: bool, s3_client
) -> int | None:
    """폴더의 미디어를 찾거나, 없으면 올리고 만든다. dry-run 에서 아직 없는 미디어는 None."""
    original_ref, files = source_files(folder, character_id=character_id, kind=kind)
    found = conn.execute(placement.find(original_ref)).first()
    if found is not None:
        return found.media_id
    if not files or files[0].variant != "original":
        raise SystemExit(f"원본이 레포에도 DB 에도 없다: {UPLOAD_DIR / folder}")
    # 변형들은 한 미디어라 한 자산(폴더)에 함께 올린다.
    stored = placement.upload_asset(character_id, kind, files, s3_client=s3_client, dry_run=dry_run)
    if dry_run:
        return None
    media_type = "image" if files[0].content_type.startswith("image/") else "video"
    media_id = conn.execute(insert(Media).values(media_type=media_type, status="ready").returning(Media.id)).scalar_one()
    for row in stored:
        conn.execute(insert(FileStore).values(media_id=media_id, **row))
    return media_id


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="쓰지 않고 무엇을 할지 출력만 한다")
    args = parser.parse_args(argv)

    engine = create_engine(get_settings().database_url_sync, pool_pre_ping=True)
    # 진입점이 외부 클라이언트를 만든다(ADR-0035 X3).
    s3_client = build_s3_client(get_settings())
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
            # 같은 폴더를 여러 자리에 걸면 두 번째부터는 방금 넣은 행을 원천 이름으로 찾는다.
            media_id = ensure_media(conn, folder, character_id=character_id,
                                    kind=KINDS.get(usage, "stage_video"), dry_run=args.dry_run,
                                    s3_client=s3_client)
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

    # 대표 사진을 얹는 잡(profile-photos·이 잡) 뒤라 여기서 축소본을 채운다. 위 트랜잭션이 커밋된
    # 뒤에 따로 돈다 — 축소본이 실패해도 자리 연결은 남고, 배포도 막지 않는다(경고만).
    from scripts import build_profile_thumbs

    build_profile_thumbs.build(engine, dry_run=args.dry_run, s3_client=s3_client)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
