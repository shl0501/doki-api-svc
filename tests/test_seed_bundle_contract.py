from __future__ import annotations

import json
import uuid
from pathlib import Path

import sqlalchemy as sa

from scripts.seed import DEFAULT_PATH, SEED_TABLES, _decode, _encode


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
    ),
    "lee-haeun": (
        "4a0d2292-c644-42ad-852f-97a892854fdd",
        "6eb9ae63-edb9-474f-98ce-53157c52098c",
        "d6d0bf24-001e-4b74-9990-a1307f684c57",
    ),
    "han-somin": (
        "495aea8d-fd46-474b-a1b3-62d718020e03",
        "e9558ae6-4120-4e5c-a683-9d578d428cf6",
        "75a6e87b-601b-4a5b-90bc-4dd8e71dd9d1",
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
    ),
}
READY_HANDLES = {
    'lee-seoyeon',
    'park-sera',
    'lee-haeun',
    'han-somin',
    'seo-jian',
}
UNAVAILABLE_HANDLES = {'yui', 'daeun'}
CHAPTER_CONTENT_FIELDS = (
    'chapter_slug',
    'title',
    'goal',
    'turn_limit',
    'chat_chapter_revision',
    'synced_at',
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

    assert bundle["alembic_revision"] == "046_opening_audio"
    assert SEED_TABLES.index("character_chapter") == SEED_TABLES.index("character") + 1
    assert bundle["table_order"].index("character_chapter") > bundle["table_order"].index("character")


def test_seed_bundle_preserves_seven_canonical_character_identities() -> None:
    records = _records(_bundle()["tables"]["character"])

    assert {record["id"]: record["handle"] for record in records} == EXPECTED_HANDLES
    assert {record["handle"]: record["character_uid"] for record in records} == EXPECTED_UIDS
    assert all(record["is_active"] is True for record in records)
    assert "chat_character_id" not in _bundle()["tables"]["character"]["columns"]


def test_seed_bundle_contains_twenty_one_fixed_chapter_slots() -> None:
    chapters = _records(_bundle()["tables"]["character_chapter"])
    handles_by_id = EXPECTED_HANDLES

    assert len(chapters) == 21
    assert {
        (handles_by_id[row["character_id"]], row["number"]): row["chapter_uid"]
        for row in chapters
    } == {
        (handle, number): uid
        for handle, uids in EXPECTED_CHAPTER_UIDS.items()
        for number, uid in enumerate(uids, start=1)
    }
    assert all(
        row["id"] == (row["character_id"] - 2) * 3 + row["number"]
        for row in chapters
    )
    ready = [row for row in chapters if handles_by_id[row["character_id"]] in READY_HANDLES]
    unavailable = [
        row for row in chapters if handles_by_id[row["character_id"]] in UNAVAILABLE_HANDLES
    ]

    assert len(ready) == 15
    assert all(row[field] is not None for row in ready for field in CHAPTER_CONTENT_FIELDS)
    assert {row["turn_limit"] for row in ready} == {10}
    assert len(unavailable) == 6
    assert all(row[field] is None for row in unavailable for field in CHAPTER_CONTENT_FIELDS)
    assert "chat_chapter_id" not in _bundle()["tables"]["character_chapter"]["columns"]


def test_identity_sql_fallback_matches_seed_bundle_uids() -> None:
    sql = Path("scripts/seed_delegated_characters.sql").read_text(encoding="utf-8")

    assert "chat_character_id" not in sql
    assert "han-seoyun" not in sql
    assert "wang-dagyeong" not in sql
    assert "moon-haewon" not in sql
    assert "python -m scripts.seed load" in sql
    assert "relationship-quest-content publish" in sql

    for handle, uid in EXPECTED_UIDS.items():
        assert handle in sql
        assert uid in sql
    for uids in EXPECTED_CHAPTER_UIDS.values():
        for uid in uids:
            assert uid in sql
