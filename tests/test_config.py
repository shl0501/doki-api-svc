import runpy
from contextlib import nullcontext
from pathlib import Path

from alembic import context as alembic_context
from alembic.config import Config
import pytest
import sqlalchemy
from sqlalchemy.engine import make_url

from app.config import Settings


def _production_settings(**overrides) -> dict:
    base = {
        "_env_file": None,
        "jwt_secret": "production-secret-longer-than-thirty-two-characters",
        "allowed_hosts": "api.example.com",
    }
    base.update(overrides)
    return base


def test_default_settings_fail_closed(monkeypatch):
    """DEBUG 가 env 에서 빠지면 운영 검증이 돌아야 한다. 열린 쪽으로 떨어지면 안 된다."""
    monkeypatch.delenv("DEBUG", raising=False)
    monkeypatch.delenv("JWT_SECRET", raising=False)
    monkeypatch.delenv("ALLOWED_HOSTS", raising=False)

    assert Settings.model_fields["debug"].default is False
    with pytest.raises(ValueError, match="JWT_SECRET"):
        Settings(_env_file=None)


def test_production_requires_allowed_hosts(monkeypatch):
    monkeypatch.delenv("DEBUG", raising=False)
    monkeypatch.setenv("ALLOWED_HOSTS", "")

    with pytest.raises(ValueError, match="ALLOWED_HOSTS"):
        Settings(**_production_settings(allowed_hosts=""))


def test_production_requires_cdn_when_bucket_is_set(monkeypatch):
    """CDN 이 비면 비공개 버킷의 직접 URL 이 200 에 실려 나가 앱에서만 403 이 난다."""
    monkeypatch.delenv("DEBUG", raising=False)

    with pytest.raises(ValueError, match="CDN_BASE_URL"):
        Settings(**_production_settings(aws_s3_bucket="media", cdn_base_url=""))

    ok = Settings(
        **_production_settings(
            aws_s3_bucket="media",
            cdn_base_url="https://cdn.example.com",
            media_signing_key_id="K2TEST",
            media_signing_private_key="cGVt",
        )
    )
    assert ok.debug is False

    # 로컬은 CDN 없이 스토리지 직접 URL 로 돈다.
    local = Settings(_env_file=None, debug=True, aws_s3_bucket="media", cdn_base_url="")
    assert local.cdn_base_url == ""


def test_social_login_audiences_have_no_code_default(monkeypatch):
    monkeypatch.delenv("GOOGLE_IOS_CLIENT_ID", raising=False)
    monkeypatch.delenv("APPLE_BUNDLE_ID", raising=False)

    settings = Settings(_env_file=None, debug=True)

    assert settings.google_ios_client_id == ""
    assert settings.apple_bundle_id == ""
    assert settings.google_audiences == ()


def test_app_env_defaults_to_local_and_rejects_unknown(monkeypatch):
    monkeypatch.delenv("APP_ENV", raising=False)
    assert Settings(_env_file=None, debug=True).app_env == "local"
    with pytest.raises(ValueError):
        Settings(_env_file=None, debug=True, app_env="staging")


def test_clip_pick_settings_defaults():
    from app.config import Settings

    settings = Settings(_env_file=None)
    assert settings.gemini_model == "gemini-3.1-pro-preview"
    assert settings.gemini_base_url == "https://generativelanguage.googleapis.com/v1beta/openai/"
    assert settings.clip_pick_llm_provider == "gemini"
    assert settings.clip_pick_llm_model == "gemini-3.5-flash"
    assert settings.clip_pick_reasoning_effort == "none"


def test_local_generation_settings_are_gone():
    """대사는 chat-svc 가 만든다. 로컬 생성 경로의 설정이 되살아나면 실패해야 한다."""
    from app.config import Settings

    for name in (
        "chat_llm_provider",
        "planner_enabled",
        "planner_llm_provider",
        "planner_llm_model",
        "planner_timeout_seconds",
        "context_turn_limit",
        "gemini_reasoning_effort",
    ):
        assert name not in Settings.model_fields


@pytest.mark.parametrize(
    ("property_name", "expected_driver"),
    [
        ("database_url", "postgresql+asyncpg"),
        ("database_url_sync", "postgresql+psycopg"),
    ],
)
def test_database_urls_round_trip_reserved_components(
    property_name, expected_driver
):
    settings = Settings(
        _env_file=None,
        postgres_host="db.internal",
        postgres_port=6543,
        postgres_user="user:name@tenant/%",
        postgres_password="p@ss:/?#[]%word",
        postgres_db="db/name#fragment:@[]%",
    )

    rendered = getattr(settings, property_name)
    try:
        parsed = make_url(rendered)
    except Exception as error:  # noqa: BLE001 - malformed URLs violate the contract
        pytest.fail(f"database URL did not parse: {type(error).__name__}")

    assert isinstance(rendered, str)
    assert parsed.drivername == expected_driver
    assert parsed.username == "user:name@tenant/%"
    assert parsed.password == "p@ss:/?#[]%word"
    assert parsed.host == "db.internal"
    assert parsed.port == 6543
    assert parsed.database == "db/name#fragment:@[]%"


@pytest.mark.parametrize("offline", [True, False], ids=["offline", "online"])
def test_alembic_env_round_trips_reserved_database_url(
    monkeypatch, offline
):
    settings = Settings(
        _env_file=None,
        postgres_host="db.internal",
        postgres_port=6543,
        postgres_user="user:name@tenant/%",
        postgres_password="p@ss:/?#[]%word",
        postgres_db="db/name#fragment:@[]%",
    )
    config = Config()
    captured: dict[str, str] = {}

    class Connectable:
        def connect(self):
            return nullcontext(object())

    def configure(**kwargs):
        if "url" in kwargs:
            captured["url"] = kwargs["url"]

    def engine_from_config(configuration, **kwargs):
        captured["url"] = configuration["sqlalchemy.url"]
        return Connectable()

    monkeypatch.setattr("app.config.get_settings", lambda: settings)
    monkeypatch.setattr(alembic_context, "config", config, raising=False)
    monkeypatch.setattr(alembic_context, "is_offline_mode", lambda: offline)
    monkeypatch.setattr(alembic_context, "configure", configure)
    monkeypatch.setattr(alembic_context, "begin_transaction", nullcontext)
    monkeypatch.setattr(alembic_context, "run_migrations", lambda: None)
    monkeypatch.setattr(sqlalchemy, "engine_from_config", engine_from_config)

    try:
        runpy.run_path(Path(__file__).parents[1] / "alembic/env.py")
    except ValueError as error:
        pytest.fail(f"Alembic rejected database URL interpolation: {error}")

    assert config.get_main_option("sqlalchemy.url") == settings.database_url_sync
    parsed = make_url(captured["url"])
    assert parsed.drivername == "postgresql+psycopg"
    assert parsed.username == "user:name@tenant/%"
    assert parsed.password == "p@ss:/?#[]%word"
    assert parsed.host == "db.internal"
    assert parsed.port == 6543
    assert parsed.database == "db/name#fragment:@[]%"


def _payment_settings(**overrides) -> dict:
    """`.env` 값이 섞여 들어오지 않도록 결제 관련 키를 명시적으로 채운다."""
    base = {
        "portone_api_secret": "",
        "portone_store_id": "",
        "portone_identity_channel_key": "",
        "payment_adult_required": False,
    }
    base.update(overrides)
    return base


def test_payment_is_off_by_default():
    """키가 없으면 결제가 닫혀 있어야 한다. 기본값으로 열리면 안 된다."""
    settings = Settings(**_payment_settings())
    assert settings.portone_enabled is False


def test_payment_opens_when_both_keys_present():
    settings = Settings(
        **_payment_settings(portone_api_secret="sk", portone_store_id="store-1")
    )
    assert settings.portone_enabled is True
    assert settings.commerce_ready is False


def test_incomplete_commerce_does_not_block_production_boot():
    """법정 표시정보 누락은 결제만 닫고 마이그레이션·본인인증 부팅은 막지 않는다."""
    settings = Settings(
        **_payment_settings(
            debug=False,
            jwt_secret="production-secret-longer-than-thirty-two-characters",
            allowed_hosts="api.example.com",
            portone_api_secret="sk",
            portone_store_id="store-1",
            portone_identity_channel_key="channel-kcp",
        )
    )
    assert settings.portone_enabled is True
    assert settings.portone_identity_enabled is True
    assert settings.commerce_ready is False


def test_payment_requires_commerce_disclosures_without_blocking_portone():
    """표시정보가 미완성이어도 본인인증용 포트원 연결과 서버 부팅은 살아 있어야 한다."""
    settings = Settings(
        **_payment_settings(
            portone_api_secret="sk",
            portone_store_id="store-1",
            legal_business_registration_number="459-10-03154",
            legal_mail_order_registration_number="2026-서울노원-0001",
            legal_address="서울특별시 노원구 테스트로 1",
            legal_phone="02-0000-0000",
        )
    )
    assert settings.portone_enabled is True
    assert settings.commerce_ready is True


def test_public_business_address_omits_unit_and_redacts_terms():
    settings = Settings(debug=True, legal_address="서울특별시 테스트로 1, 2층 203호", legal_public_address="")
    assert settings.public_business_address == "서울특별시 테스트로 1"
    assert settings.redact_business_address("사업장 주소: 서울특별시 테스트로 1, 2층 203호") == "사업장 주소: 서울특별시 테스트로 1"


def test_public_address_replaces_detailed_address_in_every_language():
    settings = Settings(debug=True, legal_address="서울특별시 노원구 광운로15길 45, 2층 203호(월계동, 리치빌)")
    assert settings.public_business_address == "서울특별시 노원구 월계동 500-17"
    body = "\n".join(
        [
            "사업장 주소: 서울특별시 노원구 광운로15길 45, 2층 203호(월계동, 리치빌)",
            "- Address: 서울특별시 노원구 광운로15길 45",
            "- 所在地：서울특별시 노원구 광운로15길 45, 2층 203호(월계동, 리치빌)",
            "- पता: 서울특별시 노원구 광운로15길 45",
            "- Dirección: 서울특별시 노원구 광운로15길 45",
            "- Email address: support@example.com",
        ]
    )
    assert settings.redact_business_address(body).splitlines() == [
        "사업장 주소: 서울특별시 노원구 월계동 500-17",
        "- Address: 서울특별시 노원구 월계동 500-17",
        "- 所在地：서울특별시 노원구 월계동 500-17",
        "- पता: 서울특별시 노원구 월계동 500-17",
        "- Dirección: 서울특별시 노원구 월계동 500-17",
        "- Email address: support@example.com",
    ]


@pytest.mark.parametrize(
    "keys",
    [
        {"portone_api_secret": "sk", "portone_store_id": ""},
        {"portone_api_secret": "", "portone_store_id": "store-1"},
    ],
)
def test_half_configured_payment_keys_fail_at_boot(keys):
    """하나만 채워 두면 첫 호출에서 401 이나 "다른 상점"으로 알게 된다. 부팅 때 잡는다."""
    with pytest.raises(ValueError):
        Settings(**_payment_settings(**keys))


def test_identity_needs_its_own_channel():
    """본인인증(KCP)은 결제(KG이니시스)와 채널이 다르다.

    본인인증 계약이 늦어도 결제는 열려야 하므로, 결제 키만 있고 본인인증 채널이
    없으면 본인인증만 닫힌다.
    """
    payment_only = Settings(
        **_payment_settings(portone_api_secret="sk", portone_store_id="store-1")
    )
    assert payment_only.portone_enabled is True
    assert payment_only.portone_identity_enabled is False

    both = Settings(
        **_payment_settings(
            portone_api_secret="sk",
            portone_store_id="store-1",
            portone_identity_channel_key="channel-kcp",
        )
    )
    assert both.portone_identity_enabled is True


def test_identity_stays_closed_without_payment_keys():
    """채널키만 있고 시크릿이 없으면 호출할 방법이 없다 — 열린 것처럼 보이면 안 된다."""
    settings = Settings(
        **_payment_settings(portone_identity_channel_key="channel-kcp")
    )
    assert settings.portone_identity_enabled is False


def test_adult_gate_requires_identity_channel():
    """게이트만 켜고 본인인증 채널이 없으면 모든 결제가 출구 없이 막힌다. 부팅 때 잡는다."""
    with pytest.raises(ValueError):
        Settings(
            **_payment_settings(
                portone_api_secret="sk",
                portone_store_id="store-1",
                payment_adult_required=True,
            )
        )

    ok = Settings(
        **_payment_settings(
            portone_api_secret="sk",
            portone_store_id="store-1",
            portone_identity_channel_key="channel-kcp",
            payment_adult_required=True,
        )
    )
    assert ok.payment_adult_required is True


def test_product_policy_is_not_an_environment_setting():
    """배포 없이 바꾸는 정책은 DB(app_config)가 갖는다. env 로 되돌아오면 출처가 둘이 된다."""
    for name in (
        "photo_cooldown_turns",
        "hidden_character_ids",
        "credit_bonus_expire_days",
    ):
        assert name not in Settings.model_fields


def test_refresh_token_must_outlive_the_access_token():
    with pytest.raises(ValueError, match="JWT_REFRESH_TTL_DAYS"):
        Settings(_env_file=None, debug=True, jwt_expire_minutes=60 * 24 * 14)

    ok = Settings(_env_file=None, debug=True, jwt_refresh_ttl_days=30)
    assert ok.jwt_refresh_ttl_days == 30


def test_token_issuer_is_independent_of_the_app_name():
    settings = Settings(_env_file=None, debug=True, app_name="renamed")

    assert settings.jwt_issuer == "ping"


def test_apple_audiences_accept_a_comma_separated_list():
    settings = Settings(
        _env_file=None,
        debug=True,
        apple_bundle_id=" com.example.app , com.example.web ,com.example.app",
    )

    assert settings.apple_audiences == ("com.example.app", "com.example.web")


def test_production_requires_the_kakao_redirect_allow_list(monkeypatch):
    monkeypatch.delenv("DEBUG", raising=False)

    with pytest.raises(ValueError, match="KAKAO_ALLOWED_REDIRECT_URIS"):
        Settings(**_production_settings(kakao_rest_api_key="rest-key"))

    ok = Settings(
        **_production_settings(
            kakao_rest_api_key="rest-key",
            kakao_allowed_redirect_uris="https://app.example.com/auth/kakao",
        )
    )
    assert ok.kakao_allowed_redirect_uri_set == {"https://app.example.com/auth/kakao"}


def test_payment_email_must_finish_inside_the_worker_lease():
    """lease 가 먼저 풀리면 다른 worker 가 같은 메일을 겹쳐 보낸다."""
    with pytest.raises(ValueError, match="PAYMENT_WORKER_LEASE_SECONDS"):
        Settings(
            _env_file=None,
            debug=True,
            payment_worker_lease_seconds=60,
            payment_email_max_attempts=3,
            payment_email_read_timeout_seconds=15,
            payment_email_connect_timeout_seconds=5,
        )


@pytest.mark.parametrize(
    "overrides",
    [
        {"chat_rest_http_max_connections": 20, "chat_rest_http_max_keepalive_connections": 21},
        {"portone_http_max_connections": 4, "portone_http_max_keepalive_connections": 5},
        {
            "payment_worker_backoff_base_seconds": 120,
            "payment_worker_backoff_max_seconds": 60,
        },
    ],
)
def test_inconsistent_limits_fail_at_boot(overrides):
    with pytest.raises(ValueError):
        Settings(_env_file=None, debug=True, **overrides)


def test_production_gemini_must_be_paid_when_this_process_calls_it(monkeypatch):
    monkeypatch.delenv("DEBUG", raising=False)

    with pytest.raises(ValueError, match="GEMINI_DATA_USE_MODE"):
        Settings(
            **_production_settings(
                gemini_api_key="key",
                clip_pick_enabled=True,
                clip_pick_llm_provider="gemini",
                gemini_data_use_mode="free",
            )
        )

    # 부르지 않으면 부팅을 막지 않는다. 다른 서비스가 쓰는 Gemini 는 약관 동결 때 본다.
    ok = Settings(
        **_production_settings(
            gemini_api_key="key", clip_pick_enabled=False, gemini_data_use_mode="free"
        )
    )
    assert ok.debug is False


def test_declared_processors_are_a_comma_separated_list():
    settings = Settings(_env_file=None, debug=True, legal_ai_providers=" gemini, openai ,fish")

    assert settings.legal_ai_provider_names == ("gemini", "openai", "fish")


def test_web_host_is_empty_until_the_address_is_set():
    assert Settings(_env_file=None, debug=True).web_host == ""
    assert (
        Settings(_env_file=None, debug=True, web_base_url="https://ping.example.com/").web_host
        == "ping.example.com"
    )
