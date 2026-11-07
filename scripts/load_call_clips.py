"""통화 영상 세트를 S3에 올리고 DB에 등록한다 — 배포 잡(call-clips)용.

예전에는 생성 파이프라인이 어드민 API 로 한 편씩 올렸다. 어드민은 backoffice 로 떨어져
나가 배포되어 있지 않고, 생성하는 맥은 dev DB·버킷에 직접 쓸 수 없다. 그래서 숏츠·게시물과
같은 방식으로 레포에 파일과 목록을 넣고, 이 잡이 dev 권한으로 올린다.

묶음은 image-pipeline 의 `tools/export_call_clip_bundle.py` 가 만든다(전체 절차는
image-pipeline `docs/emotion51-pipeline.md`).

  data/call_clips.json                                    세트 목록
  data/call_clip_uploads/<캐릭터>/s<단계>/<세대>/*.mp4     영상(압축·idle 왕복본)

세트 하나마다:

- 영상을 새 자산 자리(`storage.keys`, 보호 등급)에 올린다. 자리는 무작위라 "이미 올렸나"는
  키가 아니라 원천 이름(`file_store.source_ref`)으로 판별한다(`storage.placement`). 원천 이름은
  `api-svc/characters/{id}/calls/{asset}/original.mp4` — asset 은 `{clip_key}__{세대}`(1단계) ·
  `s{단계}__{clip_key}__{세대}`(2·3단계). 옛 구조에서 키로 쓰던 문자열 그대로라, 이 잡이 예전에
  올린 영상은 다시 올리지 않는다. 그 이름의 행이 있으면 건너뛰고, 레포에서 파일을 지운 뒤에도
  행이 있으면 통과한다.
- `register_clip` 으로 media·file_store·character_clip·slot·trigger 를 만들거나 갱신한다.
  (캐릭터, clip_key, 단계, 세대) 가 같으면 행이 늘지 않는다.
- `status` 가 live 이고 `retire_other_generations` 가 켜져 있으면 같은 캐릭터·단계의 다른 세대
  클립 중 idle·reaction·followup 슬롯을 가진 live 클립을 retired 로 내린다. 누가 내렸는지
  `meta.retired_by` 에 남긴다. speaking·action 은 건드리지 않는다.
  `retire_all_play_types` 도 켜면 speaking·action 까지 전부 내린다 — 컨셉이 바뀌어 옛 세트의 어떤
  영상도 새 세트와 이어 붙일 수 없을 때(서지안 1단계).
- `supersede_special_keys` 가 켜진 특별행동 세트는 고친 편만 담은 새 세대다. 같은 캐릭터·단계의 다른
  세대 특별행동 중 clip_key 가 같은 live 클립만 내린다(나머지 편은 옛 세대 그대로 나간다). 같은 세대로
  다시 내보내면 원천 이름이 같아 새 영상이 올라가지 않으므로, 영상을 고치면 세대를 올린다.
- `supersede_keys` 는 같은 일을 감정 세트(대기·반응)에 한다. 세트 전체를 다시 만들지 않고 몇 편만 고쳐
  새 세대로 올릴 때 쓴다(서지안 1단계 대기 영상 2편). 감정 세트는 배포마다 다시 돌아 이 세대를 잠깐 내리므로,
  목록에서 고친 세대를 원래 세트보다 뒤에 둔다 — 같은 실행 안에서 다시 올리고 옛 편을 내린다.
- 특별행동 세트(`pick_role: "special"` 클립)는 감정 세트가 내리지 않는다. 감정 세트는 배포마다
  다시 돌아 다른 세대를 내리는데, 특별행동은 따로 만든 세대라 같이 내려가면 버튼 시트가 빈다.
  특별행동 클립은 `action_category`(aegyo·touch·sexy·private)로 탭을 정한다.
- `files_removed` 가 적힌 세트는 dev·prod 에 다 올라가서 레포에서 영상을 지운 것이다(러너 디스크).
  행이 있는 환경에서는 예전처럼 통과하고, 행이 없는 환경(새 로컬 DB 등)에서는 멈추지 않고 건너뛴다.
- `retire_legacy_special` 이 켜진 특별행동 세트는 그 단계 특별행동의 전부다. 같은 캐릭터·단계의 다른 세대
  클립 중 특별행동으로 분류되는 live 클립(이름으로만 특별행동이던 옛 세트의 애교·포즈 포함)을 내리고, 단계 없는
  옛 행동 버튼(character_action)도 그 캐릭터 것을 전부 끈다(is_active=false). 옛 행동은 되살리지 않는다 —
  되돌리려면 DB 에서 is_active 를 켠다.
- `status` 를 draft 로 되돌리면 이 세트가 내렸던(`retired_by` 가 이 세트인) 클립을 live 로 되살린다.

그 환경에 없는 캐릭터·단계는 건너뛴다(올리지도 않는다). 세트 하나가 커밋 하나다 — 뒤 세트가
실패해도 앞 세트가 올린 영상이 행 없이 남지 않는다. 멱등이라 매 배포 실행이 안전하다.

실행:
  uv run python -m scripts.load_call_clips [--dry-run]
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload

from app.clients import build_s3_client
from app.config import get_settings
from app.models.character.character_action import CharacterAction
from app.models.character.character_clip import CharacterClip, ClipMood, ClipPlayType, ClipStatus
from app.models.character.character import Character
from app.models.character.character_stage import CharacterStage
from app.services.character import clip_taxonomy
from app.services.storage import placement

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "data" / "call_clips.json"

#: 특별행동 클립의 탭. DB 제약(ck_character_clip_action_category)과 같다. 관능은 DB 에서 sexy 다.
ACTION_CATEGORIES = frozenset({"aegyo", "touch", "sexy", "private"})

#: 새 세트가 대신하는 슬롯. speaking(말하기)·action(행동 버튼)은 새 세트에 없어 남긴다.
REPLACED_PLAY_TYPES = frozenset({ClipPlayType.IDLE, ClipPlayType.REACTION, ClipPlayType.FOLLOWUP})


def clip_source_ref(character_id: int, stage: int, clip_key: str, generation: str) -> str:
    """이 영상의 원천 이름. 저장 위치가 아니다 — 옛 구조의 키와 같은 문자열일 뿐이다."""
    asset = f"{clip_key}__{generation}" if stage <= 1 else f"s{stage}__{clip_key}__{generation}"
    return f"api-svc/characters/{character_id}/calls/{asset}/original.mp4"


def load_manifest(path: Path = MANIFEST) -> list[dict]:
    """목록을 읽고 검증한다. 문제가 있으면 아무것도 쓰기 전에 멈춘다."""
    if not path.exists():
        return []
    sets = json.loads(path.read_text(encoding="utf-8")).get("sets", [])
    seen = set()
    for item in sets:
        owner = item.get("character_handle") or item.get("character_id")
        if owner is None:
            raise ValueError("call clip set needs character_id or character_handle")
        ident = (owner, item["stage"], item["generation"])
        if ident in seen:
            raise ValueError(f"duplicate set: {ident}")
        seen.add(ident)
        if item["status"] not in (ClipStatus.DRAFT, ClipStatus.LIVE):
            raise ValueError(f"set status must be draft or live: {ident}")
        if not 1 <= int(item["stage"]) <= 3:
            raise ValueError(f"stage must be 1..3: {ident}")
        if "__" in item["generation"] or "/" in item["generation"]:
            raise ValueError(f"generation must not contain '__' or '/': {ident}")
        keys = set()
        for clip in item["clips"]:
            key = clip["clip_key"]
            if key in keys:
                raise ValueError(f"duplicate clip_key {key}: {ident}")
            keys.add(key)
            if clip["play_type"] not in (ClipPlayType.IDLE, ClipPlayType.REACTION):
                raise ValueError(f"play_type must be idle or reaction: {key} {ident}")
            if clip["mood"] not in ClipMood.ALL:
                raise ValueError(f"mood must be good or bad: {key} {ident}")
            if clip["play_type"] == ClipPlayType.REACTION and clip.get("mood_from") not in ClipMood.ALL:
                raise ValueError(f"reaction needs mood_from: {key} {ident}")
            if clip.get("pick_role") not in (None, "emotion", "special"):
                raise ValueError(f"pick_role must be emotion or special: {key} {ident}")
            if clip.get("action_category") not in (None, *ACTION_CATEGORIES):
                raise ValueError(f"action_category must be one of {sorted(ACTION_CATEGORIES)}: {key} {ident}")
            if "/" in key or "__" in key:
                raise ValueError(f"clip_key must not contain '/' or '__': {key}")
        if not any(c["play_type"] == ClipPlayType.IDLE for c in item["clips"]) and item["status"] == ClipStatus.LIVE \
                and item.get("retire_other_generations"):
            # 대기 영상 없이 옛 세트를 내리면 통화 화면이 멈춘다.
            raise ValueError(f"a live set that retires others needs idle clips: {ident}")
    return sets


def _source_file(clip: dict, ref: str) -> placement.SourceFile:
    """올릴 영상. 파일이 없거나 목록과 크기가 다르면 아무것도 올리기 전에 멈춘다."""
    path = ROOT / clip["file"]
    if not path.is_file():
        raise RuntimeError(f"call clip file missing and not registered yet: {path}")
    if path.stat().st_size != clip["size_byte"]:
        raise RuntimeError(f"call clip size mismatch: {path}")
    return placement.SourceFile("original", "mp4", ref, "video/mp4", path)


async def apply_set(db, item: dict, *, dry_run: bool, s3_client) -> str:
    """세트 하나를 DB 에 반영한다. 돌려주는 값은 로그용 요약이다."""
    from app.services.character.clip import register_clip

    stage, generation = int(item["stage"]), item["generation"]
    if handle := item.get("character_handle"):
        cid = await db.scalar(select(Character.id).where(Character.handle == handle))
        if cid is None:
            return f"skip: character {handle} 없음"
    else:
        cid = int(item["character_id"])
    stage_id = await db.scalar(
        select(CharacterStage.id).where(CharacterStage.character_id == cid, CharacterStage.stage_no == stage)
    )
    if stage_id is None:
        return f"skip: character {cid} stage {stage} 없음"

    # 이미 등록된 영상은 그 자리를 그대로 쓰고, 없는 것만 올린다. 올릴 파일은 전부 먼저 확인한다.
    refs = {c["clip_key"]: clip_source_ref(cid, stage, c["clip_key"], generation) for c in item["clips"]}
    placed: dict[str, str] = {}
    pending: dict[str, placement.SourceFile] = {}
    for clip in item["clips"]:
        ref = refs[clip["clip_key"]]
        found = (await db.execute(placement.find(ref))).first()
        if found is not None:
            placed[clip["clip_key"]] = found.key
        elif item.get("files_removed"):
            return f"skip: character {cid} stage {stage} {generation} 영상 파일 정리됨({item['files_removed']}) · 이 환경에 없음"
        else:
            pending[clip["clip_key"]] = _source_file(clip, ref)
    if dry_run:
        return (f"character {cid} stage {stage} {generation}: {len(item['clips'])}편 등록 예정 ({item['status']})"
                f" · 올릴 영상 {len(pending)}")

    tag = f"{generation}@s{stage}"
    for clip in item["clips"]:
        idle = clip["play_type"] == ClipPlayType.IDLE
        if clip["clip_key"] in pending:
            placed[clip["clip_key"]] = placement.upload_asset(
                cid, "call_clip", [pending[clip["clip_key"]]], s3_client=s3_client
            )[0]["key"]
        await register_clip(
            db,
            character_id=cid,
            clip_key=clip["clip_key"],
            key=placed[clip["clip_key"]],
            source_ref=refs[clip["clip_key"]],
            size=clip["size_byte"],
            is_video=True,
            stage=stage,
            generation=generation,
            title=clip.get("title"),
            description=clip.get("description"),
            mood=clip["mood"],
            status=item["status"],
            source=(clip.get("meta") or {}).get("source") or "call-clips",
            meta={**(clip.get("meta") or {}), "emotion": clip.get("emotion")},
            width=clip.get("width"),
            height=clip.get("height"),
            duration=clip.get("duration"),
            slots=[{"play_type": clip["play_type"], "mood_from": None if idle else clip.get("mood_from")}],
            triggers=clip.get("triggers") or [],
            # 세트·캐릭터마다 다른 "언제 쓰는지". 비우면 코드의 공용 문구로 떨어진다.
            use_when=None if idle else (clip.get("use_when") or None),
            pick_role=None if idle else clip.get("pick_role", "emotion"),
            action_category=clip.get("action_category"),
        )

    others = (
        await db.scalars(
            select(CharacterClip)
            .options(selectinload(CharacterClip.slots))
            .where(CharacterClip.character_stage_id == stage_id, CharacterClip.generation != generation)
        )
    ).all()
    retired = restored = actions_off = 0
    if item["status"] == ClipStatus.LIVE and item.get("retire_other_generations"):
        for clip in others:
            if clip.status != ClipStatus.LIVE:
                continue
            if clip.pick_role == "special":
                continue
            if not item.get("retire_all_play_types") and not any(s.play_type in REPLACED_PLAY_TYPES for s in clip.slots):
                continue
            clip.status = ClipStatus.RETIRED
            clip.meta = {**(clip.meta or {}), "retired_by": tag}
            retired += 1
    if item["status"] == ClipStatus.LIVE and (item.get("supersede_special_keys") or item.get("supersede_keys")):
        # 고친 편만 새 세대로 올린다. 같은 clip_key 의 옛 세대만 내리고 나머지는 그대로 둔다.
        # supersede_special_keys 는 특별행동만, supersede_keys 는 감정 세트(대기·반응)만 본다.
        special = bool(item.get("supersede_special_keys"))
        for clip in others:
            if clip.status == ClipStatus.LIVE and (clip.pick_role == "special") == special and clip.clip_key in refs:
                clip.status = ClipStatus.RETIRED
                clip.meta = {**(clip.meta or {}), "retired_by": tag}
                retired += 1
    if item["status"] == ClipStatus.LIVE and item.get("retire_legacy_special"):
        # 이 세트가 이 단계 특별행동의 전부다 — 다른 세대의 특별행동과 단계 없는 옛 행동 버튼을 내린다.
        for clip in others:
            if clip.status == ClipStatus.LIVE and clip_taxonomy.clip_mode(clip.clip_key, clip.pick_role) == "special":
                clip.status = ClipStatus.RETIRED
                clip.meta = {**(clip.meta or {}), "retired_by": tag}
                retired += 1
        actions_off = (
            await db.execute(
                update(CharacterAction)
                .where(CharacterAction.character_id == cid, CharacterAction.is_active.is_(True))
                .values(is_active=False)
            )
        ).rowcount or 0
    if item["status"] == ClipStatus.DRAFT:
        for clip in others:
            if clip.status == ClipStatus.RETIRED and (clip.meta or {}).get("retired_by") == tag:
                clip.status = ClipStatus.LIVE
                clip.meta = {k: v for k, v in clip.meta.items() if k != "retired_by"}
                restored += 1
    await db.flush()
    return (f"character {cid} stage {stage} {generation}: {len(item['clips'])}편 {item['status']}"
            f" · 내림 {retired} · 되살림 {restored}" + (f" · 옛 행동 끔 {actions_off}" if actions_off else ""))


async def run(
    sets: list[dict], *, dry_run: bool, s3_client, database_url: str | None = None
) -> list[str]:
    engine = create_async_engine(database_url or get_settings().database_url, pool_pre_ping=True)
    try:
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        async with session_factory() as db:
            lines = []
            for item in sets:
                lines.append(await apply_set(db, item, dry_run=dry_run, s3_client=s3_client))
                if not dry_run:
                    await db.commit()
        return lines
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="쓰지 않고 무엇을 할지 출력만 한다")
    args = parser.parse_args(argv)

    sets = load_manifest()
    if not sets:
        print("call clips: 등록할 세트가 없다")
        return 0
    # 진입점이 외부 클라이언트를 만든다(ADR-0035 X3).
    s3_client = build_s3_client(get_settings())
    for line in asyncio.run(run(sets, dry_run=args.dry_run, s3_client=s3_client)):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
