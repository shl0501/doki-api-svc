from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_JWT_SECRET = "dokilabs-dev-secret-change-in-production"
MIN_JWT_SECRET_LENGTH = 32
ChatLLMProvider = Literal["stub", "solar", "grok", "openai", "gemini"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "dokilabs-backend"
    debug: bool = True

    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_user: str = "postgres"
    postgres_password: str = "password"
    postgres_db: str = "dokilabs"

    google_ios_client_id: str = (
        "442075169906-n0u8tkfdrkbvjml117bvhhcame5n55aj.apps.googleusercontent.com"
    )
    google_web_client_id: str = ""
    apple_bundle_id: str = "com.dokilabs.dokilabs"
    jwt_secret: str = DEV_JWT_SECRET
    jwt_expire_minutes: int = 60 * 24 * 7
    cors_origins: str = ""
    allowed_hosts: str = ""

    # --- character chat (poc 이식 — docs/superpowers/specs/2026-07-15-character-chat-port-design.md) ---
    chat_llm_provider: ChatLLMProvider = "gemini"
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3.1-pro-preview"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    gemini_reasoning_effort: str | None = None  # None=모델 기본. pro-preview 바닥은 "low"
    xai_api_key: str | None = None
    grok_model: str = "grok-4.5"
    xai_base_url: str = "https://api.x.ai/v1"
    solar_api_key: str | None = None
    solar_model: str = "solar-pro3"
    upstage_base_url: str = "https://api.upstage.ai/v1"
    openai_api_key: str | None = None
    openai_model: str = "gpt-5.4-mini"
    openai_base_url: str = "https://api.openai.com/v1"
    # planner: 검증 구성 유지(poc ADR-0010) — 비-reasoning grok 고정.
    # 전환 검토는 poc 별도 스펙(planner-model-switch predesign) 진행 중, env로 추종.
    planner_enabled: bool = True
    planner_llm_provider: ChatLLMProvider = "grok"
    planner_llm_model: str | None = "grok-4.20-0309-non-reasoning"
    planner_timeout_seconds: float = 3.0
    context_turn_limit: int = 80
    character_data_dir: Path = Path("data/characters")

    # 채팅 사진: 직전 사진 이후 이만큼의 텍스트 턴이 쌓여야 다음 사진을 보낸다.
    # 0이면 매 턴 보낸다(테스트 기본값). 중복 제외가 방 단위라 총량은 캐릭터가 가진
    # 장수가 상한이고, 이 값은 소진 속도만 정한다 — 운영에서는 올려 잡는다.
    photo_cooldown_turns: int = 0

    # 관리자 페이지 로그인 비밀번호. 비어 있으면 관리자 로그인은 항상 거부된다.
    admin_password: str = ""
    admin_token_expire_minutes: int = 60 * 12

    # AWS S3 / CDN (이미지 저장)
    aws_access_key_id: str = ""
    aws_secret_access_key: str = ""
    aws_s3_bucket: str = ""
    aws_s3_region: str = "ap-northeast-2"
    aws_s3_prefix: str = "media"
    cdn_base_url: str = ""

    @property
    def google_audiences(self) -> tuple[str, ...]:
        values = (
            self.google_ios_client_id.strip(),
            self.google_web_client_id.strip(),
        )
        return tuple(dict.fromkeys(value for value in values if value))

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+asyncpg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def database_url_sync(self) -> str:
        return (
            f"postgresql+psycopg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def cors_origin_list(self) -> list[str]:
        if not self.cors_origins.strip():
            return []
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def allowed_host_list(self) -> list[str]:
        if not self.allowed_hosts.strip():
            return []
        return [host.strip() for host in self.allowed_hosts.split(",") if host.strip()]

    @model_validator(mode="after")
    def validate_security_settings(self) -> "Settings":
        if self.debug:
            return self

        if self.jwt_secret == DEV_JWT_SECRET or len(self.jwt_secret) < MIN_JWT_SECRET_LENGTH:
            raise ValueError(
                "JWT_SECRET must be a unique value with at least 32 characters in production"
            )

        if not self.allowed_host_list:
            raise ValueError("ALLOWED_HOSTS must be set in production")

        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
