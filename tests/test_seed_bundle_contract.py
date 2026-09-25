from __future__ import annotations

import json
import uuid
from pathlib import Path

import sqlalchemy as sa
import pytest

from scripts.seed import DEFAULT_PATH, SEED_TABLES, TERMS_TABLE, _decode, _encode


@pytest.mark.parametrize("tables", [
    {"character_chapter": {}},
    {"character_stage_intro": {}},
    {"character_stage": {"columns": ["id", "stage_no"]}},
])
def test_legacy_stage_seed_is_rejected(tables):
    from scripts.seed import validate_stage_bundle

    with pytest.raises(ValueError):
        validate_stage_bundle({"tables": tables})


EXPECTED_HANDLES = {
    2: "lee-seoyeon",
    3: "yui",
    4: "park-sera",
    5: "lee-haeun",
    6: "han-somin",
    7: "daeun",
    8: "seo-jian",
}
EXPECTED_UIDS = {
    "lee-seoyeon": "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe",
    "yui": "ca032208-a974-58be-943f-c649315bea1d",
    "park-sera": "79a8a81a-aa02-4a97-b4de-36e37bd923ae",
    "lee-haeun": "481c1c0e-d1c8-46c1-bd9c-823660c1e39a",
    "han-somin": "b505a441-2f48-4616-9c87-d6a16589d7b5",
    "daeun": "4f2bfbbb-5ddb-5377-8e7d-898f56c731ec",
    "seo-jian": "d52fae6c-e439-4b47-beb7-8c00485be58f",
}
EXPECTED_CHAPTER_UIDS = {
    "lee-seoyeon": (
        "74d2ca6b-83b0-4cc4-94c2-5d61e0962166",
        "4b0be885-922a-406c-9f66-31a048155c93",
        "d0a2c19d-3ea5-4d37-9f7a-0fcea8a37ac5",
        "0a7c5ad6-a7a4-42aa-b1a7-f582ee0d6afa",
    ),
    "yui": (
        "682ec65a-47db-58ca-af00-37d625bda195",
        "3133331d-b81a-5c83-848b-5efee750b794",
        "116c6f1e-d6ac-577a-bf77-de17474b5571",
    ),
    "park-sera": (
        "8912e677-4f33-47b5-9cc3-a4a5c4c2a9e9",
        "e91b589c-5f3a-47eb-a5f7-1cb27fc5ffe1",
        "63d777c8-a83c-430f-b58b-8dd2911e3c4a",
        "a7c0f1e2-5d3b-4c9e-9f21-7b6e2d4c8a10",
    ),
    "lee-haeun": (
        "4a0d2292-c644-42ad-852f-97a892854fdd",
        "6eb9ae63-edb9-474f-98ce-53157c52098c",
        "d6d0bf24-001e-4b74-9990-a1307f684c57",
        "ca9ccf9d-bdf1-428c-b010-9bf2728c06ba",
    ),
    "han-somin": (
        "495aea8d-fd46-474b-a1b3-62d718020e03",
        "e9558ae6-4120-4e5c-a683-9d578d428cf6",
        "75a6e87b-601b-4a5b-90bc-4dd8e71dd9d1",
        "754c4f04-d557-4b10-a025-9550766b57e7",
    ),
    "daeun": (
        "9ee7afad-e25b-51b0-9336-5c02d6bbdd8a",
        "ec6ed41b-3a8c-5f55-bdf7-c1c2f4e4169d",
        "7acb72dd-2143-5fdd-ac88-354ab2790b8e",
    ),
    "seo-jian": (
        "d999f04d-58ec-47d5-863f-551d92f977b2",
        "a680cd90-ccf9-4e4e-9001-be0b2a9c95b3",
        "290a798c-aa11-4d8b-815f-a69594e25f01",
        "9780c8c6-9beb-4ed8-af13-1bc067105012",
    ),
}
EXPECTED_FREE_CHAT_UIDS = {
    "lee-seoyeon": "0a7c5ad6-a7a4-42aa-b1a7-f582ee0d6afa",
    "park-sera": "a7c0f1e2-5d3b-4c9e-9f21-7b6e2d4c8a10",
    "lee-haeun": "ca9ccf9d-bdf1-428c-b010-9bf2728c06ba",
    "han-somin": "754c4f04-d557-4b10-a025-9550766b57e7",
    "seo-jian": "9780c8c6-9beb-4ed8-af13-1bc067105012",
}
EXPECTED_REVISIONS = {
    "lee-seoyeon": (
        "lee-seoyeon-first-meeting-cafe-v8",
        "lee-seoyeon-first-date-exhibition-v8",
        "lee-seoyeon-some-date-yajang-v8",
        "lee-seoyeon-video-call-v1",
    ),
    "yui": (None, None, None),
    "park-sera": (
        "park-sera-first-meeting-club-v11",
        "park-sera-date-hotel-cafe-v11",
        "park-sera-date-hotel-lounge-v11",
        "park-sera-video-call-v1",
    ),
    "lee-haeun": (
        "lee-haeun-reunion-cafe-v9",
        "lee-haeun-date-bookstore-v8",
        "lee-haeun-date-home-v8",
        "lee-haeun-video-call-v1",
    ),
    "han-somin": (
        "han-somin-first-meeting-cafe-v9",
        "han-somin-date-park-v8",
        "han-somin-date-rehearsal-room-v8",
        "han-somin-video-call-v1",
    ),
    "daeun": (None, None, None),
    "seo-jian": (
        "seo-jian-study-library-v9",
        "seo-jian-walk-campus-street-v9",
        "seo-jian-date-walk-home-v9",
        "seo-jian-video-call-v1",
    ),
}
READY_HANDLES = {
    "lee-seoyeon",
    "park-sera",
    "lee-haeun",
    "han-somin",
    "seo-jian",
}
UNAVAILABLE_HANDLES = {"yui", "daeun"}
SYNC_CONTENT_FIELDS = (
    "stage_slug",
    "title",
    "goal",
    "chat_content_revision",
    "synced_at",
)


def _bundle() -> dict:
    return json.loads(Path(DEFAULT_PATH).read_text(encoding="utf-8"))


def _records(spec: dict) -> list[dict]:
    return [dict(zip(spec["columns"], row, strict=True)) for row in spec["rows"]]


def test_seed_loader_decodes_uuid_columns() -> None:
    value = "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe"
    column = sa.Column("character_uid", sa.Uuid(as_uuid=True))

    assert _decode(value, column) == uuid.UUID(value)


def test_seed_exporter_encodes_uuid_columns() -> None:
    value = uuid.UUID("c6fca6ba-406f-4ec2-a3dd-9677f7215dfe")

    assert _encode(value) == str(value)


def test_seed_bundle_declares_the_final_catalog_revision_and_table_order() -> None:
    bundle = _bundle()

    assert bundle["alembic_revision"] == "093_character_voice_language"
    assert SEED_TABLES.index("character_stage") == SEED_TABLES.index("character") + 1
    assert bundle["table_order"].index("character_stage") > bundle["table_order"].index("character")
    # 음성 묶음은 캐릭터가 FK 로 가리키므로 캐릭터보다 먼저 들어간다(ADR-0025).
    assert SEED_TABLES.index("character_voice") < SEED_TABLES.index("character_voice_language") < SEED_TABLES.index("character")
    assert bundle["table_order"].index("character_voice_language") < bundle["table_order"].index("character")
    # 약관은 authored 시드(data/seed/terms/)다 — 스냅샷 번들에 들어오면 안 된다.
    assert TERMS_TABLE not in SEED_TABLES
    assert TERMS_TABLE not in bundle["table_order"]


def test_seed_bundle_contains_one_chargeable_credit_package() -> None:
    packages = _records(_bundle()["tables"]["credit_package"])
    chargeable = [row for row in packages if int(row["price"] or 0) > 0]

    assert chargeable == [
        {
            "id": 5,
            "paid_credit": 100,
            "bonus_credit": 10,
            "price": 1000,
        }
    ]


def test_seed_bundle_preserves_canonical_character_identities_and_activation() -> None:
    records = _records(_bundle()["tables"]["character"])

    assert {record["id"]: record["handle"] for record in records} == EXPECTED_HANDLES
    assert {record["handle"]: record["character_uid"] for record in records} == EXPECTED_UIDS
    assert {
        record["handle"] for record in records if record["is_active"] is True
    } == READY_HANDLES
    assert {
        record["handle"] for record in records if record["is_active"] is False
    } == UNAVAILABLE_HANDLES
    # 채팅 위임은 값으로 결정된다(ADR-0017). 번들이 지금 제공되는 캐릭터만 켜 둬야
    # 새 환경이 chat-svc 에 콘텐츠가 없는 캐릭터로 502 를 내지 않는다.
    assert {
        record["handle"] for record in records if record["chat_enabled"] is True
    } == READY_HANDLES
    assert {
        record["handle"] for record in records if record["chat_enabled"] is False
    } == UNAVAILABLE_HANDLES
    assert "chat_character_id" not in _bundle()["tables"]["character"]["columns"]


def test_seed_bundle_gives_every_character_a_korean_voice_bundle() -> None:
    """캐릭터마다 묶음 하나(이름 = handle)와 ko 행 하나. 통화가 409 로 떨어지는 캐릭터가 없어야 한다."""
    bundle = _bundle()
    characters = _records(bundle["tables"]["character"])
    voices = {row["id"]: row for row in _records(bundle["tables"]["character_voice"])}
    languages = _records(bundle["tables"]["character_voice_language"])

    assert {voices[record["voice_id"]]["name"] for record in characters} == set(EXPECTED_HANDLES.values())
    assert {row["character_voice_id"] for row in languages} == set(voices)
    assert {row["language"] for row in languages} == {"ko"}
    assert len({(row["character_voice_id"], row["language"]) for row in languages}) == len(languages)
    assert all(uuid.UUID(row["voice_id"]) for row in languages)


def test_seed_bundle_contains_complete_free_chat_ledger() -> None:
    chapters = _records(_bundle()["tables"]["character_stage"])
    handles_by_id = EXPECTED_HANDLES

    assert len(chapters) == 26
    assert {"stage_uid", "mode", "entry_relationship_stage", "display_name", "title"} <= set(_bundle()["tables"]["character_stage"]["columns"])
    assert {
        (handles_by_id[row["character_id"]], row["stage_no"]): row["stage_uid"]
        for row in chapters
    } == {
        (handle, number): uid
        for handle, uids in EXPECTED_CHAPTER_UIDS.items()
        for number, uid in enumerate(uids, start=1)
    }
    assert all(
        row["mode"] == ("MISSION" if row["stage_no"] <= 3 else "FREE_CHAT")
        for row in chapters
    )
    ready = [row for row in chapters if handles_by_id[row["character_id"]] in READY_HANDLES]
    unavailable = [
        row for row in chapters if handles_by_id[row["character_id"]] in UNAVAILABLE_HANDLES
    ]

    assert len(ready) == 20
    assert all(row[field] is not None for row in ready for field in SYNC_CONTENT_FIELDS)
    assert len(unavailable) == 6
    assert all(row[field] is None for row in unavailable for field in SYNC_CONTENT_FIELDS)
    assert all(
        row["entry_relationship_stage"] == {1: "STRANGER", 2: "ACQUAINTANCE", 3: "FLIRTING"}.get(
            row["stage_no"], "DATING"
        )
        for row in chapters
    )
    assert all(
        row["turn_limit"] == (10 if row["mode"] == "MISSION" else None)
        for row in chapters
    )
    assert {
        handles_by_id[row["character_id"]]: row["stage_uid"]
        for row in chapters
        if row["mode"] == "FREE_CHAT"
    } == EXPECTED_FREE_CHAT_UIDS
    assert {
        (handles_by_id[row["character_id"]], row["stage_no"]): row[
            "chat_content_revision"
        ]
        for row in chapters
    } == {
        (handle, number): revision
        for handle, revisions in EXPECTED_REVISIONS.items()
        for number, revision in enumerate(revisions, start=1)
    }
    assert "chat_chapter_id" not in _bundle()["tables"]["character_stage"]["columns"]
