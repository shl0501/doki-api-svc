import psycopg

from tests.migrations.conftest import _downgrade, _rows, _upgrade


BASE = "099_app_config_settings_store"
REVISION = "100_preregister_offer"


def _offer_packages(url: str) -> list[tuple]:
    rows = _rows(
        url,
        "SELECT id, paid_credit, bonus_credit, price, offer_code FROM credit_package "
        "WHERE offer_code IS NOT NULL ORDER BY id",
    )
    return [
        (r["id"], r["paid_credit"], r["bonus_credit"], r["price"], r["offer_code"])
        for r in rows
    ]


def test_upgrade_adds_four_offer_packages_and_a_closed_switch(migration_db):
    _upgrade(REVISION)

    assert _offer_packages(migration_db) == [
        (101, 300, 30, 2500, "preregister"),
        (102, 550, 80, 4500, "preregister"),
        (103, 1200, 200, 9500, "preregister"),
        (104, 2500, 500, 18900, "preregister"),
    ]
    switch = _rows(
        migration_db,
        "SELECT value, is_public FROM app_config WHERE key = 'promo.preregister.enabled'",
    )
    # 가격을 운영자가 확인하기 전에는 열리면 안 된다.
    assert [(r["value"], r["is_public"]) for r in switch] == [("false", True)]
    bonus = _rows(
        migration_db,
        "SELECT value, is_public FROM app_config WHERE key = 'promo.preregister.bonus_credits'",
    )
    assert [(r["value"], r["is_public"]) for r in bonus] == [("30", True)]
    assert _rows(migration_db, "SELECT count(*) AS n FROM app_preregistration") == [
        {"n": 0}
    ]


def test_upgrade_leaves_existing_packages_as_regular_products(migration_db):
    _upgrade(BASE)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        connection.execute(
            "INSERT INTO credit_package (id, paid_credit, bonus_credit, price) "
            "VALUES (5, 100, 10, 1000)"
        )

    _upgrade(REVISION)

    assert _rows(
        migration_db, "SELECT offer_code FROM credit_package WHERE id = 5"
    ) == [{"offer_code": None}]


def test_upgrade_does_not_take_over_an_id_someone_already_uses(migration_db):
    _upgrade(BASE)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        connection.execute(
            "INSERT INTO credit_package (id, paid_credit, bonus_credit, price) "
            "VALUES (101, 999, 0, 7777)"
        )

    _upgrade(REVISION)

    assert _rows(
        migration_db,
        "SELECT paid_credit, price, offer_code FROM credit_package WHERE id = 101",
    ) == [{"paid_credit": 999, "price": 7777, "offer_code": None}]
    assert [row[0] for row in _offer_packages(migration_db)] == [102, 103, 104]


def test_upgrade_keeps_a_switch_the_operator_already_turned_on(migration_db):
    _upgrade(BASE)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        connection.execute(
            "INSERT INTO app_config (key, value, is_public) "
            "VALUES ('promo.preregister.enabled', 'true', true)"
        )

    _upgrade(REVISION)

    assert _rows(
        migration_db,
        "SELECT value FROM app_config WHERE key = 'promo.preregister.enabled'",
    ) == [{"value": "true"}]


def test_downgrade_removes_what_the_upgrade_added(migration_db):
    _upgrade(REVISION)

    _downgrade(BASE)

    columns = _rows(
        migration_db,
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = 'credit_package' ORDER BY column_name",
    )
    assert "offer_code" not in [r["column_name"] for r in columns]
    assert _rows(
        migration_db,
        "SELECT count(*) AS n FROM information_schema.tables "
        "WHERE table_name = 'app_preregistration'",
    ) == [{"n": 0}]
    assert _rows(migration_db, "SELECT count(*) AS n FROM credit_package") == [{"n": 0}]
    assert _rows(
        migration_db,
        "SELECT count(*) AS n FROM app_config WHERE key LIKE 'promo.preregister.%'",
    ) == [{"n": 0}]


def test_bonus_is_limited_to_one_per_member_by_the_database(migration_db):
    _upgrade(REVISION)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        connection.execute("INSERT INTO member (id, status) VALUES (7, 'active')")
        insert = (
            "INSERT INTO app_preregistration "
            "(contact, source, privacy_agreed, bonus_member_id) "
            "VALUES (%s, 'web_banner', true, %s)"
        )
        connection.execute(insert, ("a@example.com", 7))
        # 아직 받지 않은 신청은 몇 개든 있을 수 있다.
        connection.execute(insert, ("b@example.com", None))
        connection.execute(insert, ("c@example.com", None))
        try:
            connection.execute(insert, ("d@example.com", 7))
        except psycopg.errors.UniqueViolation:
            return
    raise AssertionError("같은 회원에게 두 번째 보너스가 들어갔다")
