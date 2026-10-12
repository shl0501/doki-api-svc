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
    9: "yoon-chaerin",
    10: "kang-harin",
    11: "han-jiwoo",
    12: "yoon-seorin",
}
EXPECTED_UIDS = {
    "lee-seoyeon": "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe",
    "yui": "ca032208-a974-58be-943f-c649315bea1d",
    "park-sera": "79a8a81a-aa02-4a97-b4de-36e37bd923ae",
    "lee-haeun": "481c1c0e-d1c8-46c1-bd9c-823660c1e39a",
    "han-somin": "b505a441-2f48-4616-9c87-d6a16589d7b5",
    "daeun": "4f2bfbbb-5ddb-5377-8e7d-898f56c731ec",
    "seo-jian": "d52fae6c-e439-4b47-beb7-8c00485be58f",
    "yoon-chaerin": "6fce0054-6e09-5472-b1d5-a6e57bec43cf",
    "kang-harin": "904e0558-b2d9-5928-ad8f-eca044922d80",
    "han-jiwoo": "0b77d66e-d4d6-57ac-8a63-fa9657e93f7e",
    "yoon-seorin": "9646325f-86df-54f7-ad7d-bb8acdf55f46",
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
    "yoon-chaerin": (
        "41be1bb6-ff88-5175-a4e4-d744dada628d",
        "68f45028-e5c7-51ce-9ecc-98b82b280844",
        "96998b88-d56e-5d51-8266-c640deb873c9",
    ),
    "kang-harin": (
        "6b874d39-e99c-55a0-b051-864b04ac9075",
        "3ad85a55-6810-5563-b05f-4db84af453b4",
        "ebf74ee9-41e7-56b1-bbd1-53c7e0321af0",
    ),
    "han-jiwoo": (
        "849920d8-0d29-5c4b-9a5c-243b12ea8d25",
        "4f19c766-5adf-5184-ab26-4ec39cb0741e",
        "2e6b437d-2a8f-588f-9305-bf6900def489",
    ),
    "yoon-seorin": (
        "fcfa2bd0-22a5-5d0c-aecc-1ab486938cce",
        "99cc0f05-60f6-54f9-b3da-b6e1856b23b6",
        "01200afe-4b8c-547f-b85f-7a64b41392eb",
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
        "lee-seoyeon-first-meeting-cafe-v5",
        "lee-seoyeon-first-date-exhibition-v5",
        "lee-seoyeon-some-date-yajang-v5",
        "lee-seoyeon-video-call-v1",
    ),
    "yui": (None, None, None),
    "park-sera": (
        "park-sera-first-meeting-club-v6",
        "park-sera-date-hotel-cafe-v6",
        "park-sera-date-hotel-lounge-v6",
        "park-sera-video-call-v1",
    ),
    "lee-haeun": (
        "lee-haeun-reunion-cafe-v5",
        "lee-haeun-date-bookstore-v5",
        "lee-haeun-date-home-v5",
        "lee-haeun-video-call-v1",
    ),
    "han-somin": (
        "han-somin-first-meeting-cafe-v5",
        "han-somin-date-park-v5",
        "han-somin-date-rehearsal-room-v5",
        "han-somin-video-call-v1",
    ),
    "daeun": (None, None, None),
    "seo-jian": (
        "seo-jian-study-library-v6",
        "seo-jian-walk-campus-street-v6",
        "seo-jian-date-walk-home-v6",
        "seo-jian-video-call-v1",
    ),
    "yoon-chaerin": (None, None, None),
    "kang-harin": (None, None, None),
    "han-jiwoo": (None, None, None),
    "yoon-seorin": (None, None, None),
}
READY_HANDLES = {
    "lee-seoyeon",
    "park-sera",
    "lee-haeun",
    "han-somin",
    "seo-jian",
}
UNAVAILABLE_HANDLES = {"yui", "daeun"}
# 등록은 됐지만 대화·통화 콘텐츠가 아직 없는 캐릭터. 단계의 제목·목표만 있다.
UPCOMING_HANDLES = {"yoon-chaerin", "kang-harin", "han-jiwoo", "yoon-seorin"}
# 그 가운데 목록에는 이미 보이는 캐릭터.
LISTED_UPCOMING_HANDLES = {"yoon-chaerin"}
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

    assert bundle["alembic_revision"] == "136_device_morning_call_alarms"
    assert SEED_TABLES.index("character_stage") == SEED_TABLES.index("character") + 1
    assert bundle["table_order"].index("character_stage") > bundle["table_order"].index("character")
    # 음성 묶음은 캐릭터가 FK 로 가리키므로 캐릭터보다 먼저 들어간다(ADR-0025).
    assert SEED_TABLES.index("character_voice") < SEED_TABLES.index("character_voice_language") < SEED_TABLES.index("character")
    # 번들의 순서는 뽑을 때 FK 의존성으로 정해진다 — 묶음이 그것을 가리키는 두 표보다 앞이면 된다.
    order = bundle["table_order"]
    assert order.index("character_voice") < min(order.index("character"), order.index("character_voice_language"))
    # 약관은 authored 시드(data/seed/terms/)다 — 스냅샷 번들에 들어오면 안 된다.
    assert TERMS_TABLE not in SEED_TABLES
    assert TERMS_TABLE not in bundle["table_order"]


def test_seed_bundle_lists_the_chargeable_credit_packages() -> None:
    packages = _records(_bundle()["tables"]["credit_package"])
    chargeable = {
        row["id"]: (row["paid_credit"], row["bonus_credit"], row["price"], row["offer_code"])
        for row in packages
        if int(row["price"] or 0) > 0
    }

    assert chargeable == {
        5: (100, 10, 1000, None),
        101: (300, 30, 2500, "preregister"),
        102: (550, 80, 4500, "preregister"),
        103: (1200, 200, 9500, "preregister"),
        104: (2500, 500, 18900, "preregister"),
        201: (500, 50, 5000, None),
        202: (1000, 200, 10000, None),
        203: (2000, 500, 20000, None),
        204: (5000, 1500, 50000, None),
    }


def test_seed_bundle_preserves_canonical_character_identities_and_activation() -> None:
    records = _records(_bundle()["tables"]["character"])

    assert {record["id"]: record["handle"] for record in records} == EXPECTED_HANDLES
    assert {record["handle"]: record["character_uid"] for record in records} == EXPECTED_UIDS
    assert {
        record["handle"] for record in records if record["is_active"] is True
    } == READY_HANDLES | LISTED_UPCOMING_HANDLES
    assert {
        record["handle"] for record in records if record["is_active"] is False
    } == UNAVAILABLE_HANDLES | (UPCOMING_HANDLES - LISTED_UPCOMING_HANDLES)
    # 채팅 위임은 값으로 결정된다(ADR-0017). 번들이 지금 제공되는 캐릭터만 켜 둬야
    # 새 환경이 chat-svc 에 콘텐츠가 없는 캐릭터로 502 를 내지 않는다.
    assert {
        record["handle"] for record in records if record["chat_enabled"] is True
    } == READY_HANDLES
    assert {
        record["handle"] for record in records if record["chat_enabled"] is False
    } == UNAVAILABLE_HANDLES | UPCOMING_HANDLES
    assert "chat_character_id" not in _bundle()["tables"]["character"]["columns"]


def test_seed_bundle_gives_every_callable_character_a_korean_voice_bundle() -> None:
    """통화가 켜진 캐릭터마다 묶음 하나(이름 = handle)와 ko 행 하나. 통화가 409 로 떨어지는 캐릭터가 없어야 한다."""
    bundle = _bundle()
    characters = _records(bundle["tables"]["character"])
    voices = {row["id"]: row for row in _records(bundle["tables"]["character_voice"])}
    languages = _records(bundle["tables"]["character_voice_language"])
    voiced = [record for record in characters if record["voice_id"] is not None]

    assert all(record["voice_id"] is not None for record in characters if record["call_enabled"])
    assert {record["handle"] for record in characters if record["voice_id"] is None} == UPCOMING_HANDLES
    assert {voices[record["voice_id"]]["name"] for record in voiced} == {record["handle"] for record in voiced}
    assert {row["character_voice_id"] for row in languages} == set(voices)
    assert {row["language"] for row in languages} == {"ko"}
    assert len({(row["character_voice_id"], row["language"]) for row in languages}) == len(languages)
    assert all(uuid.UUID(row["voice_id"]) for row in languages)


def test_seed_bundle_contains_complete_free_chat_ledger() -> None:
    chapters = _records(_bundle()["tables"]["character_stage"])
    handles_by_id = EXPECTED_HANDLES

    assert len(chapters) == 38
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
    upcoming = [row for row in chapters if handles_by_id[row["character_id"]] in UPCOMING_HANDLES]
    assert len(upcoming) == 12
    assert all(row["title"] and row["goal"] for row in upcoming)
    assert all(
        row[field] is None
        for row in upcoming
        for field in ("stage_slug", "chat_content_revision", "synced_at")
    )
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


def test_seed_bundle_files_live_in_access_class_layout() -> None:
    """새 환경이 처음부터 접근 등급 구조로 시작한다(ADR-0032) — 옛 구조 키는 번들에 없다."""
    files = _records(_bundle()["tables"]["file_store"])

    assert files
    assert all(row["key"].startswith(("api-svc/public/", "api-svc/protected/")) for row in files)
    # 적재 잡이 "이미 올렸다"를 알아보는 값. 원본에서 만든 파생물(흐린 미리보기·축소본)만 비어 있다.
    assert {row["key"].rsplit("/", 1)[1] for row in files if row["source_ref"] is None} <= {
        "blur.jpg",
        "thumb.jpg",
    }


def test_seed_bundle_story_images_point_to_media() -> None:
    panels = _records(_bundle()["tables"]["character_stage_intro_panel"])
    media_ids = {row["id"] for row in _records(_bundle()["tables"]["media"])}
    with_image = [row for row in panels if row["image_url"]]

    assert with_image
    assert all(row["image_media_id"] in media_ids for row in with_image)


def test_seed_bundle_carries_no_member_activity_counts() -> None:
    from scripts.seed import MEMBER_COUNTERS

    tables = _bundle()["tables"]
    for table, columns in MEMBER_COUNTERS.items():
        for row in _records(tables[table]):
            assert all(row[column] == 0 for column in columns)


def test_seed_loader_writes_sql_null_for_empty_json_columns() -> None:
    """번들의 null 은 값 없음이다 — JSON 의 null 값으로 들어가면 `IS NULL` 제약이 깨진다."""
    from sqlalchemy.dialects import postgresql

    from scripts.seed import _json_none_as_null

    table = sa.Table(
        "t",
        sa.MetaData(),
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("choices", postgresql.JSONB),
        sa.Column("presentation", sa.JSON),
    )
    _json_none_as_null(table)

    assert table.c.choices.type.none_as_null is True
    assert table.c.presentation.type.none_as_null is True
