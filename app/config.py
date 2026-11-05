from functools import lru_cache
from typing import Literal

from pydantic import model_validator
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL
from urllib.parse import urlsplit

DEV_JWT_SECRET = "dokilabs-dev-secret-change-in-production"
MIN_JWT_SECRET_LENGTH = 32
ChatLLMProvider = Literal["stub", "solar", "grok", "openai", "gemini"]
#: 통화 클립 선택이 쓸 수 있는 공급자. opencode 는 jev 처럼 글을 쓰지 않고 선택지마다
#: 확률을 돌려주는 모델(`/systemone`)이라 대화 공급자 목록과 따로 둔다.
ClipPickLLMProvider = Literal["stub", "solar", "grok", "openai", "gemini", "opencode"]
#: 약관의 AI 처리업체 고지에 적을 수 있는 이름. 문구는 app/legal 이 갖는다.
LEGAL_AI_PROVIDER_NAMES = frozenset({"gemini", "openai", "fish", "langfuse", "grok", "solar"})


def _comma_separated(raw: str) -> tuple[str, ...]:
    """쉼표로 구분한 값을 순서를 지키며 중복 없이 돌려준다."""
    return tuple(dict.fromkeys(part.strip() for part in raw.split(",") if part.strip()))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # 구독 판매 입구(상품 목록·구매 준비)를 연다. 스토어 검증·앱 연동 검증 전에는 켜지 않는다.
    # 이미 결제된 구독의 처리(구매 확인·갱신·환불 알림·대조·하루 혜택·크레딧 동의)는 이 값과
    # 상관없이 늘 돈다 — 꺼도 환불을 회수하고, 구독했던 회원에게 동의 없이 크레딧을 받지 않는다.
    # 상품별 판매는 `subscription_plan.sales_enabled` 가 따로 가른다.
    subscription_allowance_enabled: bool = False

    app_name: str = "ping-backend"
    # 사용자에게 보이는 서비스 이름. 회사명(LEGAL_COMPANY_NAME)과 다르다.
    service_display_name: str = "Ping"
    # 웹 서비스 주소(예: https://example.com). 안내 문구에 쓴다. 비우면 주소 없이 안내한다.
    web_base_url: str = ""
    # 기본은 꺼 둔다. 켜면 운영 검증(JWT 시크릿·ALLOWED_HOSTS)을 건너뛰고 개발 라우트와
    # 인증 우회가 함께 열리므로, 배포 env 에서 빠졌을 때 닫힌 쪽으로 떨어져야 한다.
    # 로컬은 .env 에 DEBUG=true 를 적는다.
    debug: bool = False
    # 이 프로세스가 도는 환경. CDN 주소 같은 값으로 환경을 짐작하지 않도록 배포가 명시한다.
    app_env: Literal["local", "dev", "prod"] = "local"
    api_process_role: Literal["http", "control", "combined"] = "combined"
    api_fleet_budget_manifest: str | None = None
    api_fleet_process_group: str | None = None

    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_user: str = "dokilabs"
    postgres_password: str = "dokilabs-local"
    postgres_db: str = "api_svc"

    # Bound checkout, connection setup, server SQL/locks and network commands.
    # Defaults preserve the existing pool; fleet roles may allocate smaller pools.
    db_pool_size: int = Field(default=5, ge=1)
    db_max_overflow: int = Field(default=10, ge=0)
    # Background DB occupancy inside the same pool. Four is the starting policy
    # that lets the fixed completion consumers share a database stage; it is not
    # a measured optimum and is pinned in the capacity manifest before P05.
    db_background_max_connections: int = Field(default=4, ge=0)
    db_pool_timeout_seconds: float = Field(default=2.0, gt=0, allow_inf_nan=False)
    db_connect_timeout_seconds: float = Field(default=3.0, gt=0, allow_inf_nan=False)
    db_statement_timeout_seconds: float = Field(default=5.0, ge=0.001, allow_inf_nan=False)
    db_lock_timeout_seconds: float = Field(default=2.0, ge=0.001, allow_inf_nan=False)
    db_command_timeout_seconds: float = Field(default=6.0, gt=0, allow_inf_nan=False)
    db_cleanup_timeout_seconds: float = Field(default=8.0, gt=0, allow_inf_nan=False)
    call_finalization_db_timeout_seconds: float = Field(default=15.0, gt=0, allow_inf_nan=False)

    # 앱·환경에 묶인 값이라 기본값을 두지 않는다. 비어 있으면 그 로그인 수단은 대상이
    # 없어 모든 토큰이 거절된다.
    google_ios_client_id: str = ""
    google_web_client_id: str = ""
    # 그 밖에 받아 줄 구글 토큰 audience(쉼표 구분). 안드로이드 출시 빌드는 serverClientId 로
    # 웹 클라이언트 dokilabs-shl0501-web(…4ndt…)을 고정해 쓴다(frontend AND/app/build.gradle release).
    # 서버가 이 값을 모르면 앱의 구글 로그인이 InvalidAudienceError 401 로 끊긴다. 비밀이 아니다(APK 에 공개).
    google_extra_client_ids: str = ""
    # Kakao.Auth.authorize가 반환한 웹 인가 코드를 access token으로 교환할 때만 사용한다.
    kakao_rest_api_key: str = ""
    kakao_client_secret: str = ""
    # 쉼표로 여럿 적는다. 앱은 번들 id, 웹 Sign in with Apple 은 Services ID 가 대상이다.
    apple_bundle_id: str = ""
    # 웹 카카오 로그인이 인가 코드와 함께 보내는 redirect_uri 의 허용 목록(쉼표 구분).
    # 운영에서 카카오 REST 키가 있는데 이 목록이 비면 부팅을 거절한다.
    kakao_allowed_redirect_uris: str = ""
    jwt_secret: str = DEV_JWT_SECRET
    # 토큰의 `iss`. 앱 이름과 따로 둔다 — 이름을 바꿨다고 발급된 토큰이 전부 거절되면 안 된다.
    # 이 값을 바꾸면 그 순간 모든 access 토큰이 무효가 되고 클라이언트는 refresh 로 다시 받는다.
    jwt_issuer: str = "ping"
    jwt_expire_minutes: int = 60 * 24 * 7
    jwt_refresh_ttl_days: int = Field(default=14, ge=1)
    # 소셜 로그인 id_token 을 검증할 때 허용하는 시계 오차(초). Apple·Google 공통.
    jwt_clock_skew_seconds: int = Field(default=60, ge=0)
    cors_origins: str = ""
    allowed_hosts: str = ""
    # HSTS. DEBUG 가 아닐 때만 나간다. includeSubDomains 는 도메인 전체에 걸리므로
    # 같은 도메인 아래에 HTTPS 가 아닌 호스트가 있으면 끈다.
    hsts_max_age_seconds: int = Field(default=31_536_000, ge=0)
    hsts_include_subdomains: bool = True
    # uvicorn 이 프록시(ALB) 뒤에서 클라이언트 주소를 읽는 방법과 유휴 연결 유지 시간.
    # keep-alive 는 로드밸런서의 유휴 제한보다 길어야 끊긴 연결로 요청이 가지 않는다.
    server_proxy_headers: bool = True
    server_forwarded_allow_ips: str = "127.0.0.1"
    server_keep_alive_timeout_seconds: int = Field(default=5, ge=1)
    # 종료 신호 뒤 열린 연결(SSE 중계 포함)을 기다리는 상한. 넘기면 uvicorn 이 연결을 닫고 lifespan
    # 종료로 넘어간다 — 클라이언트는 `Last-Event-ID` 로 재개한다. 없으면 무한 대기라 SIGKILL 로 끝난다.
    # 사다리: 이 값 < 감독자 shutdown_seconds(20) < 배포 계약 stop_timeout(30).
    server_graceful_shutdown_timeout_seconds: int = Field(default=15, ge=1)
    # 필수 약관을 개정할 때 올린다. 클라이언트는 이 값과 회원 동의 버전을 비교한다.
    terms_consent_version: int = 1

    # --- 운영자·통신판매업자·개인정보 보호책임자 표시 ---
    # 2026-09-25에 운영자가 확정한 값만 기본값으로 둔다. 통신판매업 신고번호와 전화는
    # 아직 없으므로 비워 두며, 예시값으로 결제 공개 조건을 우회하지 않는다.
    legal_company_name: str = "도키랩스"
    legal_representative_name: str = "이상현"
    legal_business_registration_number: str = "459-10-03154"
    legal_mail_order_registration_number: str = ""
    legal_address: str = "서울시 노원구 월계동 500-17"
    # 화면·약관에 공개하는 사업장 주소. 층·호수 같은 상세 주소는 싣지 않는다.
    # 비우면 legal_address 에서 층·호수를 떼어 쓴다(LEGAL_PUBLIC_ADDRESS 로 바꿀 수 있다).
    legal_public_address: str = "서울특별시 노원구 월계동 500-17"
    legal_phone: str = ""
    legal_support_email: str = "owner@example.com"
    privacy_officer_name: str = "이상현"
    privacy_officer_email: str = "owner@example.com"
    # 이용자의 대화·음성이 실제로 넘어가는 외부 AI 처리업체(쉼표 구분). 개인정보처리방침의
    # 국외 이전 고지가 이 목록으로 만들어진다.
    #
    # 이 서비스의 설정에서 유도하지 않는다. 대사는 chat-svc 가, 음성은 voice-svc 가,
    # 받아쓰기는 streaming-gateway 가 만들어서 이 서비스의 설정만 봐서는 알 수 없다.
    # 어느 서비스든 업체를 더하거나 빼면 이 값을 고치고 약관을 개정한다.
    legal_ai_providers: str = "gemini,openai,fish,langfuse"
    # Fish Audio 는 무료 모델과 유료 플랜의 데이터 이용 조건이 다르다. 무료 모델은 요청이
    # 모델 개선에 쓰일 수 있고, 유료 플랜은 요청 내용을 보관하지 않는다. 음성을 만드는
    # 것은 voice-svc 라 이 값은 그쪽의 FISH_AUDIO_MODEL 과 맞아야 한다. Gemini 와 같이
    # 운영 약관은 paid 로만 동결할 수 있다.
    fish_data_use_mode: Literal["free", "paid"] = "free"

    # --- LLM 제공자. 이 서비스가 부르는 곳은 통화 클립 선택뿐이다 ---
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3.1-pro-preview"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    # Gemini Developer API 는 유료 서비스와 무료 서비스의 입력 데이터 이용 조건이
    # 다르다. 법적 문서를 게시할 때 어느 조건인지 추측하지 않도록 배포가 명시한다.
    # 소비자 대화를 다루는 운영 환경은 반드시 billing 이 연결된 paid 로 둔다.
    gemini_data_use_mode: Literal["free", "paid"] = "free"
    xai_api_key: str | None = None
    grok_model: str = "grok-4.5"
    xai_base_url: str = "https://api.x.ai/v1"
    solar_api_key: str | None = None
    solar_model: str = "solar-pro3"
    upstage_base_url: str = "https://api.upstage.ai/v1"
    openai_api_key: str | None = None
    openai_model: str = "gpt-5.4-mini"
    # 통화 받아쓰기(STT)는 여기 없다 — voice-svc 가 게이트웨이 소켓으로 한다(streaming-gateway decisions 13).
    openai_base_url: str = "https://api.openai.com/v1"
    #: OpenCode Zen. 통화 클립 선택을 jev 로 돌릴 때만 쓴다(CLIP_PICK_LLM_PROVIDER=opencode).
    opencode_api_key: str | None = None
    opencode_model: str = "jev-1.13"
    opencode_base_url: str = "https://opencode.ai/zen/v1"

    # 사진 쿨다운·감출 캐릭터·게스트 한도 같은 제품 정책은 여기 없다. 배포 없이 바꾸는
    # 값이라 DB(`app_config`)가 갖는다 — app/services/app_settings.py.

    # 관계 진행 정산을 chat-svc 에 위임한다. 비어 있으면 로컬 값만 쓴다.
    chat_svc_base_url: str = ""
    chat_svc_internal_token: str = ""
    # `/internal/capacity` 를 읽는 열쇠. 비우면 chat-svc 토큰을 그대로 받는다(예전 동작).
    # 채우면 이 값만 받는다 — 운영 조회용 열쇠가 새도 서비스 간 호출 권한은 넘어가지 않는다.
    internal_ops_token: str = ""
    chat_svc_timeout_seconds: float = Field(default=3.0, gt=0, allow_inf_nan=False)
    # Chat batch endpoint가 먼저 배포되고 과거 결과 크기를 확인한 뒤 켠다.
    chat_history_batch_enabled: bool = False

    #: 사용자 활동 기록(event_log). 기본은 꺼 둔다 — 켜기 전까지 record() 는
    #: 큐가 없어 즉시 반환하므로 어디서 불러도 비용이 없다.
    event_log_enabled: bool = True
    #: voice-svc 주소(base, `/api/v1` 없이)와 제품 토큰(voice-svc `API_TOKEN`). 커밋된 턴의 저장된
    #: 음성을 다시 듣는 경로가 배달 원장·자산 본문을 부를 때 쓴다. 비우면 그 경로는 503 이다.
    voice_service_url: str = ""
    voice_service_token: str = ""
    #: 커밋된 스트림 턴의 저장된 음성을 다시 듣는 경로(`…/turns/{id}/voice`)가 voice-svc 배달
    #: 원장·자산 본문을 부를 때의 제한. 재생은 사용자가 결과를 기다리는 요청이라 끊으면 실패다.
    voice_asset_timeout_seconds: float = Field(default=10.0, gt=0, allow_inf_nan=False)
    #: 자산 한 개의 바이트 상한. voice-svc 가 잘못 답해도 프로세스 메모리를 삼키지 않게 막는다.
    voice_asset_max_bytes: int = Field(default=16 * 1024 * 1024, ge=1)
    #: 재생 응답의 `Cache-Control: private, max-age`. 커밋된 턴의 자산은 불변이라 길게 잡는다.
    voice_replay_cache_seconds: int = Field(default=3600, ge=0)
    # 턴 하나는 대사 생성이 끝나야 해서 훨씬 길다.
    call_finalization_poll_seconds: float = Field(default=1.0, gt=0, allow_inf_nan=False)
    chat_svc_turn_timeout_seconds: float = Field(default=45.0, gt=0, allow_inf_nan=False)

    # 내부 서비스(chat·voice, Cloud Map 주소) 호출의 연결 수립 재시도 횟수. 롤링 교체 중 DNS 가
    # 아직 듣지 않는 태스크·막 사라진 태스크를 가리키는 창(TTL 10s)을 호출자가 덮는다(인프라 ADR v1/003).
    # 요청이 전송된 뒤의 실패는 재시도하지 않는다 — 멱등성과 무관.
    internal_http_connect_retries: int = Field(default=2, ge=0)
    # Finite REST lanes share one pool; history cannot spend finalization reserve.
    chat_rest_http_max_connections: int = Field(default=20, ge=1)
    chat_rest_http_max_keepalive_connections: int = Field(default=10, ge=0)
    chat_rest_short_concurrency: int = Field(default=8, ge=1)
    chat_history_lookup_concurrency: int = Field(default=8, ge=1)
    chat_finalization_http_concurrency: int = Field(default=4, ge=1)
    chat_rest_max_waiters: int | None = Field(default=None, ge=0)
    chat_rest_wait_seconds: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    call_finalization_concurrency: int = Field(default=2, ge=1)
    # Durable lifecycle command transport rollout; legacy calls remain default.
    chat_lifecycle_commands_enabled: bool = False
    # The request that commits a session or end intent performs that command's
    # first dispatch itself instead of waiting for a fixed consumer. The fixed
    # consumers keep running for recovery and for anything a request left.
    chat_inline_dispatch_enabled: bool = True

    # --- 멈춘 정산 정리와 재발 방지 (LLD-B) ---
    # 모두 꺼진 채 들어간다. 꺼져 있으면 정산 워커는 예전과 똑같이 움직인다.
    # 정산 실패가 이 횟수나 기간을 넘으면 재시도를 멈추고 정산 없는 종료로 넘긴다(B-4).
    # 횟수·기간은 상한이 켜진 뒤의 첫 실패부터 센다.
    finalization_failure_cap_enabled: bool = False
    finalization_failure_cap: int = Field(default=60, ge=1)
    finalization_failure_window_seconds: float = Field(default=21600.0, gt=0, allow_inf_nan=False)
    # 정산이 실패한 뒤 chat-svc 실행 상태의 `assessment.blocked` 가 참이면 정산 없는 종료로
    # 넘긴다(B-3). chat-svc 가 그 필드를 내지 않으면 켜 두어도 예전 동작이다.
    finalization_blocked_close_enabled: bool = False
    # 오래 idle 로 남은 원장을 chat-svc 상태로 다시 확인한다(B-5). 제어 프로세스에서만 돈다.
    finalization_idle_sweep_enabled: bool = False
    finalization_idle_sweep_interval_seconds: float = Field(default=600.0, gt=0, allow_inf_nan=False)
    finalization_idle_sweep_age_seconds: float = Field(default=900.0, gt=0, allow_inf_nan=False)
    # 활동 없이 열려 있는 통화를 닫는다(B-6). 과금 값은 바꾸지 않는다. 제어 프로세스에서만 돈다.
    stale_call_sweep_enabled: bool = False
    stale_call_sweep_interval_seconds: float = Field(default=300.0, gt=0, allow_inf_nan=False)
    stale_call_idle_minutes: int = Field(default=30, ge=1)

    # --- chat-svc 대화 SSE 중계 ---
    # 운영 스트림 라우트를 열지 여부. 기본은 꺼 둔다 — 마이그레이션만 먼저 올리고
    # 카나리로 확인한 뒤 켠다. 꺼져 있으면 :stream 라우트가 404 다.
    chat_stream_enabled: bool = False
    chat_reply_suggestions_enabled: bool = False
    # 프로세스 하나가 동시에 처리하는 추천 발화 요청 수. 넘으면 503 이다.
    chat_reply_suggestions_max_active: int = Field(default=32, ge=1)
    # Enable only with process-owned Chat generation and compatible reconnect clients.
    chat_stream_bounded_relay_enabled: bool = False
    # Requires migration 074 and compatible Chat events; accepted work drains after disabling.
    chat_event_driven_recovery_enabled: bool = False
    chat_bound_run_admission_enabled: bool = False
    chat_run_events_enabled: bool = False
    chat_stream_relay_max_frames: int = Field(default=32, ge=1)
    chat_stream_relay_max_bytes: int = Field(default=65_536, ge=1)
    chat_stream_relay_process_max_bytes: int = Field(default=8_388_608, ge=1)
    chat_stream_relay_max_age_seconds: float = Field(default=10.0, gt=0, allow_inf_nan=False)
    chat_stream_relay_send_timeout_seconds: float = Field(default=5.0, gt=0, allow_inf_nan=False)
    # 종단(output_ready·failed)을 흘린 뒤 칩(assessment_ready)을 더 기다리는 창.
    # chat-svc 의 ASSESSMENT_GRACE_SECONDS 와 같은 값이어야 한다 — 저쪽이 이만큼
    # 연결을 붙들고 있으므로 이쪽이 더 짧으면 칩을 놓친다. 칩이 오면 즉시 닫는다.
    chat_stream_assessment_grace_seconds: float = Field(default=20.0, gt=0)
    # SSE 프레임 하나를 버퍼링할 최대 바이트. JSON 파싱 전에 자른다.
    chat_stream_max_frame_bytes: int = 262_144
    # 프로세스 하나가 동시에 물고 있을 다운스트림 스트림 수. 넘으면 503 이다.
    chat_stream_max_concurrent_streams: int = 100
    chat_stream_max_preparing_requests: int | None = Field(default=None, ge=1)
    chat_stream_max_active_streams: int | None = Field(default=None, ge=1)
    # 프로세스/replica 수와 무관한 회원·캐릭터별 영속 미완료 참조 상한.
    chat_stream_max_unfinished_per_pair: int = Field(default=64, ge=1)
    # 공유 httpx 풀. 다운스트림 스트림 수를 모두 담을 수 있어야 한다.
    chat_stream_http_max_connections: int = 120
    chat_stream_http_max_keepalive_connections: int = 20
    # 업스트림 스트림에서 이 시간 동안 아무 바이트도 오지 않으면 끊는다. 비우면 기다림에
    # 끝이 없다(예전 동작). chat-svc 는 10초마다 keepalive 를 보내므로 그보다 넉넉히 길게 둔다.
    chat_stream_idle_read_timeout_seconds: float | None = Field(
        default=None, gt=0, allow_inf_nan=False
    )
    # 스트림 실패 응답 계약(LLD-C). 꺼져 있으면 run 을 열지 못한 이유는 로그
    # (`chat_stream.open_rejected`)에만 남고 응답은 예전 502 CHAT_STREAM_UNAVAILABLE 이다.
    # 켜면 정상 진행 상태(턴 한도, 정산 대기, 열 챕터 없음)를 409 고유 코드로, 콘텐츠 문제를
    # 503 CHAPTER_UNAVAILABLE 로 답하고, 이전 run 정산을 SETTLEMENT_WAIT_SECONDS 만 기다린다.
    # 구버전 클라이언트가 409 를 어떻게 다루는지 확인하고 클라이언트 업데이트 비율이 기준을
    # 넘은 뒤 켠다.
    chat_stream_typed_failures_enabled: bool = False
    settlement_wait_seconds: float = Field(default=3.0, gt=0, allow_inf_nan=False)

    # --- 통화 클립 선택 LLM ---
    # 응답 생성과 분리한다. 하는 일이 "후보 7개 중 하나 고르기"라 큰 모델이 필요 없고,
    # 매 턴 두 번(reaction·followup) 부르므로 단가가 그대로 비용이 된다.
    #
    clip_pick_enabled: bool = True
    # OpenAI 잔액 소진이 곧 모든 후속 영상을 none 으로 만들었던 장애를 겪었다. API가
    # 이미 사용하는 Gemini 키를 기본으로 삼아, 별도 CLIP_PICK 설정이 없는 배포도
    # 검증된 공급자를 사용하게 한다.
    clip_pick_llm_provider: ClipPickLLMProvider = "gemini"
    clip_pick_llm_model: str = "gemini-3.5-flash"
    # 생각을 끄고 쓴다. flash 계열은 기본값이 생각을 켜 두는데, 이 일은 후보 40개를
    # 보고 하나 고르는 분류라 생각이 붙는 만큼 그대로 지연이 된다.
    # 실측(후보 40편·프롬프트 1.8k토큰, 3회 중앙):
    #   gpt-4.1-nano       1.23s  wave/none 을 골랐다 — 말의 속뜻을 놓친다
    #   3.5-flash  none    1.43s  pouting 85
    #   3.7-flash  low     1.78s  pouting 90
    #   3.1-flash-lite none 1.04s  giggle 을 1위로 — 가장 빠르지만 덜 맞는다
    # 0.2초 더 쓰고 판단을 사는 쪽을 택했다. 이 클립은 말이 끝난 뒤에 쓰여서
    # 6~10초의 여유가 있고, 속도보다 "삐진 말에 삐진 몸짓"이 나오는 게 중요하다.
    # flash 계열은 기본이 생각을 켜 두므로 이 분류에서는 명시적으로 끈다.
    clip_pick_reasoning_effort: str | None = "none"
    # 모델에게 판단 한 문장을 함께 쓰게 할지.
    #
    # 이 문장은 화면에 안 나가고 로그에만 남는다. 대신 출력이 30토큰쯤 늘어 그만큼
    # 느려진다 — 실측(36케이스)에서 이것만 빼도 p90 이 1.94초에서 1.33초로 내려갔다.
    # 수용률은 92%→89%(1건 차이)로 사실상 같았다.
    #
    # 평소엔 끈다. 이상한 몸짓이 나온 걸 쫓을 때만 CLIP_PICK_JUDGMENT=true 로 켠다.
    clip_pick_judgment: bool = False
    # 있으면 좋은 선택이지 기다릴 것이 아니다. 넘기면 무작위 선택으로 떨어진다.
    clip_pick_timeout_seconds: float = Field(default=2.5, gt=0, allow_inf_nan=False)
    # opencode(jev) 전용. jev 는 후보마다 확률을 주는데, 이 값 아래인 후보는 순위에
    # 넣지 않는다 — 글로 답하는 모델에게 "어색한 것은 넣지 마라"고 한 것과 같은 자리다.
    # 평가(evals/clip_pick, 100건)에서 0.05 로 쟀다.
    clip_pick_min_prob: float = Field(default=0.05, ge=0, le=1, allow_inf_nan=False)
    # 통화 클립 목록을 프로세스 메모리에 담아 두는 시간. 클립을 올린 뒤 통화에 반영되기까지의
    # 최대 지연이다. 0 이면 담아 두지 않는다.
    call_clips_cache_seconds: float = Field(default=60.0, ge=0, allow_inf_nan=False)

    # Concurrency is always bounded. Only RPM/TPM have shadow/off modes.
    api_provider_capacity_mode: Literal["off", "shadow", "enforce"] = "shadow"
    api_provider_max_concurrent: int = Field(default=4, ge=1)
    api_provider_max_waiters: int = Field(default=16, ge=0)
    api_provider_wait_seconds: float = Field(default=0.25, gt=0, allow_inf_nan=False)
    api_provider_rpm: int | None = Field(default=None, ge=1)
    api_provider_tpm: int | None = Field(default=None, ge=1)
    api_provider_output_token_reserve: int | None = Field(default=None, ge=1)

    # --- FCM 푸시 발송 ---
    # Firebase 콘솔 > 프로젝트 설정 > 서비스 계정에서 받은 JSON 파일 경로.
    # 비워 두면 발송기가 통째로 꺼진다 — 토큰 등록은 그대로 되고 보내기만 안 한다.
    # 키 파일은 절대 리포에 넣지 않는다(.gitignore 확인).
    fcm_credentials_file: str = ""
    # ECS SecureString 주입용. 파일과 동시에 지정하면 발송 시작을 거절한다.
    fcm_credentials_json: SecretStr = SecretStr("")
    fcm_timeout_seconds: float = 10.0

    # --- 포트원(PortOne) V2 결제 ---
    # 시크릿이 비어 있으면 결제 라우트가 통째로 503 이다. 결제는 돈이 오가는 일이라
    # "키가 없으면 조용히 성공한 척" 하는 degrade 를 두지 않는다.
    #
    # 운영과 테스트가 **같은 도메인**을 쓴다. 나이스페이처럼 샌드박스 호스트가 따로
    # 있지 않고 채널(channelKey)로 갈리므로, base_url 로 테스트 여부를 판정하지
    # 않는다 — 판정할 수 없다. 테스트로 돌리려면 채널키를 테스트 채널로 바꾼다.
    portone_api_secret: str = ""
    portone_store_id: str = ""
    portone_base_url: str = "https://api.portone.io"
    portone_timeout_seconds: float = 30.0
    portone_http_max_connections: int = Field(default=10, ge=1)
    portone_http_max_keepalive_connections: int = Field(default=5, ge=0)
    # 단건 결제에 쓸 채널(KG이니시스). 관리자콘솔 > 결제연동 > 채널 관리에서 발급된다.
    portone_channel_key: str = ""
    # 정기결제(빌링키 발급)에 쓸 채널.
    #
    # **일반결제와 정기결제는 계약이 따로 돈다.** 정기결제는 카드사 심사가 더 붙어
    # 늦게 열리고, 실제로 콘솔에서도 별개 건으로 진행된다. 채널 키를 하나만 두면
    # 일반결제만 계약된 시점에 카드 등록 창이 그 채널로 열려 거절당한다 — 사용자
    # 눈에는 "카드 등록이 중단되었습니다" 로만 보인다.
    #
    # 비어 있으면 빌링키 발급·정기결제 청구만 503 이고 단건 결제는 그대로 열린다.
    # 한 채널이 둘을 다 덮는 환경(테스트 채널)에서는 `PORTONE_CHANNEL_KEY` 와 같은
    # 값을 넣는다. 같은 값이라도 **적어 두게 하는 것**이 요점이다 — 정기결제가
    # 열려 있는지를 설정 파일만 보고 알 수 있어야 한다.
    portone_billing_channel_key: str = ""
    # 해외 접속자(CloudFront-Viewer-Country 가 KR 이 아닌 요청)의 PayPal 채널.
    # 포트원 콘솔에서 PayPal 을 연결한 채널의 키다. KG이니시스 채널과 **다른 채널**이다.
    # 비어 있으면 해외 결제만 닫힌다(`payment_available=false`, prepare 503) — 국내 카드
    # 결제는 그대로 열린다.
    portone_paypal_channel_key: str = ""
    # 해외 PayPal 을 포트원을 거치지 않고 PayPal REST(Orders v2)로 직접 받는다.
    # developer.paypal.com 의 앱 Client ID·Secret 이다. **둘 다 있으면 포트원 PayPal 채널보다
    # 먼저 쓴다** — 포트원 PayPal 계약을 기다리지 않고 해외 결제를 열기 위해서다.
    # Client ID 는 브라우저 SDK 에 그대로 나가는 공개 값이고, Secret 은 서버만 쓴다.
    paypal_client_id: str = ""
    paypal_client_secret: str = ""
    # "live" 면 api-m.paypal.com, "sandbox" 면 api-m.sandbox.paypal.com.
    paypal_environment: Literal["live", "sandbox"] = "live"
    paypal_timeout_seconds: float = 30.0
    # 본인인증에 쓸 채널(KCP 휴대폰 본인인증). 결제 채널과 **다른 채널**이다.
    # 비어 있으면 본인인증 라우트만 503 이고 결제에는 영향이 없다.
    portone_identity_channel_key: str = ""
    # 성인인증 없이는 결제를 막는다.
    #
    # 본인인증(KCP) 계약이 열린 뒤에 켠다. 켜면 `/payments/prepare` 와
    # `/payments/billing/charge` 가 인증된 성인(연 나이 19 이상)만 통과시킨다 —
    # 인증 전이면 IDENTITY_VERIFICATION_REQUIRED, 인증했지만 미성년이면
    # ADULT_REQUIRED 로 끊는다. 본인인증 채널이 닫혀 있는데 이 플래그만 켜면
    # 모든 결제가 출구 없이 막히므로, 그 조합은 부팅에서 거절한다.
    payment_adult_required: bool = False
    # 웹훅 시크릿(whsec_...). 관리자콘솔에서 웹훅을 등록할 때 발급된다.
    # 비어 있으면 웹훅을 **검증할 수 없으므로 적립하지 않는다** — 받은 기록만 남긴다.
    portone_webhook_secret: str = ""
    # 사전신청이 들어오면 알릴 곳. Discord 또는 Slack 의 수신 웹훅 주소다. 비어 있으면
    # 알리지 않는다. 주소를 아는 사람은 그 채널에 글을 쓸 수 있으므로 비밀로 다룬다.
    preregister_notify_webhook_url: str = ""
    # 결제가 끝난 뒤 사용자를 돌려보낼 곳(앱 스킴 또는 웹 URL). 모바일 결제창은
    # 리다이렉트로 돌아오므로 이 값이 없으면 결제창을 띄울 수 없다.
    portone_redirect_url: str = ""
    # PG·카드사 심사용 웹 결제 페이지(`/checkout`)를 연다.
    #
    # 심사관이 결제창이 실제로 뜨는 것을 눈으로 봐야 입점 심사가 진행된다. 앱만
    # 있으면 열어 볼 URL 을 낼 수 없어서 이 페이지가 필요하다.
    #
    # **기본값은 꺼짐이다.** 이 페이지는 게스트 로그인으로 아무나 주문을 만들 수
    # 있으므로, 심사 기간에만 켜고 끝나면 다시 끈다.
    portone_checkout_demo_enabled: bool = False
    # 기한 지난 결제 준비를 닫고 결제 outbox(메일·보상 취소)를 소비하는 전용 경량 worker.
    # 여러 프로세스에서 켜져도 DB lease와 SKIP LOCKED로 한 건은 하나만 잡는다.
    payment_worker_enabled: bool = True
    payment_worker_poll_seconds: float = Field(default=1.0, gt=0, allow_inf_nan=False)
    payment_worker_lease_seconds: int = Field(default=60, ge=60)
    payment_worker_max_attempts: int = Field(default=8, ge=1)
    # 실패한 작업을 다시 잡기까지의 대기. base × 2^(시도-1) 로 늘고 max 에서 멈춘다.
    payment_worker_backoff_base_seconds: int = Field(default=15, ge=1)
    payment_worker_backoff_max_seconds: int = Field(default=3600, ge=1)
    # 준비된 주문이 결제 없이 살아 있는 시간.
    payment_prepare_ttl_minutes: int = Field(default=30, ge=1)
    # 결제사 호출(포트원 사전등록·PayPal 주문 생성·빌링키 결제)을 건 요청이 잡는 임대 시간.
    # 같은 주문의 다른 요청·worker 는 이 동안 호출도 조회 판정도 하지 않는다. 호출 제한
    # 시간보다 길어야 한다(PayPal 은 토큰 발급 + 주문 생성 두 번). 빌링키 결제 호출 중에
    # 임대가 끝나면 다른 쪽이 "기록 없음"을 실패로 닫을 수 있다(`billing.py`).
    payment_provider_call_lease_seconds: int = Field(default=120, ge=1)
    # API 안에서 시작하지 않는다. python -m app.morning_call_worker 전용 프로세스.
    morning_call_poll_seconds: float = Field(default=1.0, gt=0, allow_inf_nan=False)
    morning_call_batch_size: int = Field(default=500, ge=1, le=1000)
    morning_call_delivery_concurrency: int = Field(default=8, ge=1, le=64)
    # 울리기 시작해서 받을 수 있는 시간. 지나면 회차가 만료되고 부재중 알림이 간다.
    # 전화처럼 30초만 울린다(2026-10-12, 2분 → 30초).
    morning_call_expiry_seconds: int = Field(default=30, ge=30, le=600)
    morning_call_lease_seconds: int = Field(default=60, ge=30, le=300)
    morning_call_max_attempts: int = Field(default=6, ge=1, le=20)
    # 비어 있으면 메일 outbox는 안전하게 PENDING으로 남고 성공 처리하지 않는다.
    # AWS SES verified identity 주소를 넣으면 boto3 기본 자격 체인으로 발송한다.
    payment_email_from: str = ""
    payment_email_region: str = "ap-northeast-2"
    # 메일 호출 한 번의 상한. 재시도까지 합친 최악 시간이 worker lease 보다 길면 lease 가
    # 먼저 풀려 다른 worker 가 같은 메일을 겹쳐 보낼 수 있다(부팅에서 검사한다).
    payment_email_connect_timeout_seconds: float = Field(default=5.0, gt=0, allow_inf_nan=False)
    payment_email_read_timeout_seconds: float = Field(default=15.0, gt=0, allow_inf_nan=False)
    payment_email_max_attempts: int = Field(default=2, ge=1)

    # --- 오류 원인 기록과 동시 접속 지표 (LLD-D) ---
    # 전부 기본은 꺼져 있다. 배포한 뒤 하나씩 켠다.
    # 오류 응답(4xx·5xx)에 `X-Error-Code` 헤더를 붙인다. 요청 기록 미들웨어가 이 헤더를
    # 읽어 `api.request` 와 완료 로그 줄에 코드를 남긴다. 본문의 `detail.code` 와 같은 값이다.
    error_code_header_enabled: bool = False
    # `api.request` 기록과 요청 완료 로그 줄을 로그 필터가 바로 읽을 수 있는 최상위 JSON
    # 필드(event·httpMethod·route·statusCode·durationMs·requestId·errorCode)로도 남긴다.
    structured_request_log_enabled: bool = False
    # 요청 밖(배경 작업)에서 chat-svc 를 부를 때 `X-Request-Id: job-<uuid>` 를 만들어 보내고,
    # 헤더가 없던 정산·종료 명령(chat_svc_lifecycle)에도 요청 ID 를 싣는다.
    # 끄면 예전처럼 헤더를 생략하고 chat-svc 가 자기 ID 를 만든다.
    chat_svc_job_request_id_enabled: bool = False
    # 클립 선택 실패 로그에 공급자·모델·상태 코드·메시지 앞부분을 싣고, 일정 간격으로
    # `clip_pick.outcome` 집계 로그를 남긴다.
    clip_pick_failure_detail_enabled: bool = False
    clip_pick_outcome_interval_seconds: float = Field(default=300.0, gt=0, allow_inf_nan=False)
    # 열린 대화 스트림·진행 중 통화·최근 5분 활동 회원 수를 CloudWatch EMF 로그로 남긴다.
    observability_gauges_enabled: bool = False
    observability_gauges_interval_seconds: float = Field(default=60.0, gt=0, allow_inf_nan=False)
    # 관리자 강제 취소 창구(`/api/v1/admin/payments/...`)를 여는 열쇠.
    #
    # **비어 있으면 창구가 닫힌다(401).** 관리자 계정 체계가 아직 없어 공유 토큰으로
    # 대신하는데, 그렇다면 "설정을 안 했을 때 열려 있는" 사고만은 막아야 한다.
    # 회원 토큰과 섞지 않는다 — 이 창구는 남의 결제를 취소할 수 있다.
    admin_api_token: str = ""
    # 결제대행사·스토어 심사용 로그인(`POST /api/v1/auth/review`). 심사 담당자는 우리 서비스의
    # 카카오·구글 계정으로 들어올 수 없고, 결제 전 휴대폰 본인인증도 할 수 없다.
    #
    # **둘 중 하나라도 비어 있으면 창구가 닫힌다(404).** 비밀번호 원문은 두지 않고 SHA-256
    # 해시(hex)만 둔다. 심사가 끝나면 값을 지워 닫는다.
    review_login_id: str = ""
    review_login_password_sha256: str = ""

    # --- 인앱결제(애플 App Store · 구글 Play) 소모성 크레딧 ---
    # 비어 있으면 그 스토어의 검증 라우트만 503 이다. 판매 스위치는 원격 설정
    # `payment.iap_enabled` 가 따로 쥔다(ADR-0031).
    #
    # 애플: StoreKit 2 `Transaction.jwsRepresentation` 을 애플 루트 인증서 체인으로
    # 오프라인 검증한다. API 키가 필요 없다. 번들 id 는 앱 것(`APPLE_BUNDLE_ID` 와 달리 하나).
    apple_iap_bundle_id: str = ""
    # App Store Connect 의 앱 Apple ID(숫자). 운영(Production) 거래 검증에 필요하다.
    apple_iap_app_apple_id: str = ""
    # 이 서버가 받는 "본래" 환경. Production 이어도 샌드박스 거래를 함께 검증·지급한다 —
    # App Review 심사관은 운영 빌드에서 샌드박스 계정으로 결제한다. Sandbox 면 샌드박스만.
    apple_iap_environment: Literal["Sandbox", "Production"] = "Production"
    # 구글: Play Developer API `purchases.products.get` 으로 구매를 조회한다.
    google_play_package_name: str = ""
    # 서비스 계정 키 JSON 파일을 **base64 로 한 줄** 인코딩한 값.
    google_play_service_account_json: str = ""
    # RTDN(Pub/Sub push) 수신 URL 의 `?token=` 값. 비면 RTDN 라우트가 503 이다.
    google_rtdn_token: str = ""
    # 오퍼월(무료 충전소) 포스트백 서명 시크릿. 공급자 키마다 하나(`OFFERWALL_SECRET_<키 대문자>`).
    # 공급자 설정(켜기·파라미터 이름·서명 방식)은 `app_config.offerwall.providers` 에 있고 시크릿만
    # 여기 둔다 — DB 행은 운영 화면·백업으로 퍼진다. 비면 그 공급자의 포스트백은 503 이다.
    # 여기 없는 키로 공급자를 더하면 같은 이름의 환경변수를 직접 읽는다(`services.credit.offerwall`).
    offerwall_secret_pincrux: str = ""
    offerwall_secret_tnk: str = ""
    offerwall_secret_adpopcorn: str = ""

    # S3 호환 오브젝트 스토리지 / CDN (미디어 저장)
    # 정적 키는 로컬·S3 호환 스토리지용. 배포에서는 비워 두고 태스크 역할(IAM)이 자격이다 —
    # infra 가 미디어 버킷의 `api-svc/` 접두사 권한을 그 역할에 준다(v3/006).
    aws_access_key_id: str = ""
    aws_secret_access_key: str = ""
    aws_s3_bucket: str = ""
    aws_s3_region: str = "ap-northeast-2"
    # 비우면 AWS S3. 값을 주면 그 엔드포인트로 붙는다 — Cloudflare R2·MinIO 같은
    # S3 호환 스토리지로 옮길 때 이 한 줄만 바꾸면 된다(R2 예:
    # https://<account_id>.r2.cloudflarestorage.com, region 은 auto).
    # file_store.key 가 상대 경로(`api-svc/...`)라 객체를 같은 키로 복사하면 DB 는 손댈 게 없다.
    aws_s3_endpoint_url: str = ""
    # 스토리지 호출의 상한. 요청 경로에서 부르므로 boto 기본값(60초·60초)에 맡기지 않는다.
    s3_connect_timeout_seconds: float = Field(default=5.0, gt=0, allow_inf_nan=False)
    s3_read_timeout_seconds: float = Field(default=30.0, gt=0, allow_inf_nan=False)
    s3_max_attempts: int = Field(default=3, ge=1)
    cdn_base_url: str = ""
    # 미디어 주소 서명(CloudFront 서명 주소, infra v3/009). `api-svc/public/` 밖의 주소는 전부
    # 이 키로 서명해 내려준다 — CDN 은 서명 없는 요청을 거절한다.
    # KEY_ID 는 CloudFront 공개 키 ID(비밀 아님), PRIVATE_KEY 는
    # RSA 비밀 키 PEM 을 **base64 로 한 줄** 인코딩한 값이다(.env 는 한 줄만 받는다).
    # 둘 다 비면 서명 없이 내려준다 — 로컬·테스트용. 운영에서는 부팅이 막는다.
    media_signing_key_id: str = ""
    media_signing_private_key: SecretStr = SecretStr("")
    # 같은 객체의 주소가 유지되는 구간(초). 서명의 유효 시간은 이 값~두 배다.
    # 줄이면 공유된 주소가 빨리 죽지만 클라이언트 캐시가 그만큼 자주 빗나간다.
    media_signing_window_seconds: int = Field(default=43200, ge=600)

    @property
    def portone_enabled(self) -> bool:
        """포트원 서버 API를 호출할 수 있는지 나타낸다.

        본인인증과 결제가 같은 API 시크릿을 공유하므로 이것만으로 유료 결제가
        열렸다고 보면 안 된다. 실제 결제 가능 여부는 ``commerce_ready`` 로 본다.
        """
        return bool(self.portone_api_secret.strip())

    @property
    def commerce_ready(self) -> bool:
        """포트원 연결과 통신판매업자 표시정보가 모두 준비돼야 결제를 연다."""
        return self.portone_enabled and not self.commerce_missing_fields

    @property
    def portone_identity_enabled(self) -> bool:
        """본인인증은 결제와 따로 켜진다 — 본인인증 계약이 결제보다 늦을 수 있다."""
        return self.portone_enabled and bool(self.portone_identity_channel_key.strip())

    @property
    def portone_paypal_enabled(self) -> bool:
        """해외 PayPal 결제도 국내 카드와 따로 켜진다 — 채널 연결이 따로 돌기 때문이다."""
        return self.portone_enabled and bool(self.portone_paypal_channel_key.strip())

    @property
    def paypal_direct_enabled(self) -> bool:
        """PayPal REST 직접 연동. Client ID·Secret 이 둘 다 있어야 켜진다."""
        return bool(self.paypal_client_id.strip() and self.paypal_client_secret.strip())

    @property
    def paypal_api_base(self) -> str:
        if self.paypal_environment == "sandbox":
            return "https://api-m.sandbox.paypal.com"
        return "https://api-m.paypal.com"

    @property
    def portone_billing_enabled(self) -> bool:
        """정기결제도 단건 결제와 따로 켜진다 — 계약이 따로 돌기 때문이다."""
        return self.portone_enabled and bool(self.portone_billing_channel_key.strip())

    @property
    def apple_iap_ready(self) -> bool:
        """애플 거래를 검증할 수 있는가. 운영 환경은 앱 Apple ID 까지 있어야 한다."""
        if not self.apple_iap_bundle_id.strip():
            return False
        if self.apple_iap_environment == "Production":
            return self.apple_iap_app_apple_id.strip().isdigit()
        return True

    @property
    def google_play_ready(self) -> bool:
        return bool(
            self.google_play_package_name.strip()
            and self.google_play_service_account_json.strip()
        )

    @property
    def legal_ai_provider_names(self) -> tuple[str, ...]:
        return _comma_separated(self.legal_ai_providers)

    @property
    def web_host(self) -> str:
        """안내 문구에 쓰는 웹 주소의 호스트. 설정하지 않았으면 빈 문자열."""
        return urlsplit(self.web_base_url.strip()).netloc

    @property
    def apple_audiences(self) -> tuple[str, ...]:
        return _comma_separated(self.apple_bundle_id)

    @property
    def kakao_allowed_redirect_uri_set(self) -> frozenset[str]:
        return frozenset(_comma_separated(self.kakao_allowed_redirect_uris))

    @property
    def google_audiences(self) -> tuple[str, ...]:
        values = (
            self.google_ios_client_id.strip(),
            self.google_web_client_id.strip(),
            *_comma_separated(self.google_extra_client_ids),
        )
        return tuple(dict.fromkeys(value for value in values if value))

    @property
    def database_url(self) -> str:
        return self._database_url("postgresql+asyncpg")

    @property
    def database_url_sync(self) -> str:
        return self._database_url("postgresql+psycopg")

    def _database_url(self, drivername: str) -> str:
        return URL.create(
            drivername=drivername,
            username=self.postgres_user,
            password=self.postgres_password,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        ).render_as_string(hide_password=False)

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

    @property
    def legal_missing_fields(self) -> tuple[str, ...]:
        """게시를 막을 만큼 반드시 있어야 하는 값만 본다.

        예전에는 사업자등록번호·통신판매업 신고번호·주소·전화까지 전부 요구해서,
        아직 아무것도 팔지 않는 무료 단계에서는 약관을 아예 게시할 수 없었다.
        전자상거래법의 통신판매업자 표시 의무는 유료 판매를 시작할 때 생기므로
        그때 채우게 하고, 그전까지는 없는 번호를 지어내지 않는다.

        반면 개인정보 보호책임자는 유·무료를 가리지 않는다(개인정보 보호법 제31조).
        """
        required = {
            "LEGAL_COMPANY_NAME": self.legal_company_name,
            "LEGAL_REPRESENTATIVE_NAME": self.legal_representative_name,
            "LEGAL_SUPPORT_EMAIL": self.legal_support_email,
            "PRIVACY_OFFICER_NAME": self.privacy_officer_name,
            "PRIVACY_OFFICER_EMAIL": self.privacy_officer_email,
        }
        return tuple(name for name, value in required.items() if not value.strip())

    @property
    def commerce_missing_fields(self) -> tuple[str, ...]:
        """유료 판매를 켜기 전에 채워야 하는 통신판매업자 표시사항."""
        required = {
            "LEGAL_BUSINESS_REGISTRATION_NUMBER": self.legal_business_registration_number,
            "LEGAL_MAIL_ORDER_REGISTRATION_NUMBER": self.legal_mail_order_registration_number,
            "LEGAL_ADDRESS": self.legal_address,
            "LEGAL_PHONE": self.legal_phone,
        }
        return tuple(name for name, value in required.items() if not value.strip())

    @property
    def public_business_address(self) -> str:
        """공개 화면에는 운영자가 정한 공개 주소(없으면 건물 단위 주소)까지만 표시한다."""
        import re

        if self.legal_public_address.strip():
            return self.legal_public_address.strip()
        address = self.legal_address.split(",", 1)[0].strip()
        return re.sub(r"\s+\d+(?:층|호)(?:\s.*)?$", "", address).strip()

    def redact_business_address(self, text: str) -> str:
        """DB·동결 약관에 남아 있는 이전 사업장 주소도 공개 응답에서는 공개 주소로 바꾼다."""
        import re

        public = self.public_business_address
        if self.legal_address.strip():
            text = text.replace(self.legal_address, public)
        label_pattern = re.compile(
            r"^(\s*(?:-\s*)?)(사업장 주소|사업장소재지|Address|Business address|所在地|事業所所在地|पता|व्यवसाय का पता"
            r"|Dirección|Dirección comercial)(\s*[:：]\s*)(.+)$"
        )
        lines = []
        for line in text.splitlines():
            match = label_pattern.match(line)
            if match:
                prefix, label, separator, value = match.groups()
                if public:
                    value = public
                else:
                    value = re.sub(r"\s+\d+(?:층|호)(?:\s.*)?$", "", value.split(",", 1)[0]).strip()
                line = f"{prefix}{label}{separator}{value}"
            lines.append(line)
        return "\n".join(lines)

    @property
    def company_info(self) -> str:
        """채워진 항목만 줄로 낸다. 빈 값을 빈칸으로 남겨 두면 표시한 척이 된다."""
        if self.legal_missing_fields:
            return ""
        rows = [
            ("상호", self.legal_company_name),
            ("대표자", self.legal_representative_name),
            ("사업자등록번호", self.legal_business_registration_number),
            ("통신판매업 신고번호", self.legal_mail_order_registration_number),
            ("사업장 주소", self.public_business_address),
            ("전화", self.legal_phone),
            ("고객지원", self.legal_support_email),
        ]
        return "\n".join(f"{label}: {value}" for label, value in rows if value.strip())

    @model_validator(mode="after")
    def validate_security_settings(self) -> "Settings":
        if self.chat_event_driven_recovery_enabled and not (
            self.chat_run_events_enabled and self.chat_lifecycle_commands_enabled and self.chat_history_batch_enabled
        ):
            raise ValueError("CHAT_EVENT_DRIVEN_RECOVERY_ENABLED requires run events, lifecycle commands and batch history")
        if self.db_lock_timeout_seconds > self.db_statement_timeout_seconds:
            raise ValueError("DB_LOCK_TIMEOUT_SECONDS must not exceed DB_STATEMENT_TIMEOUT_SECONDS")
        if self.db_statement_timeout_seconds >= self.db_command_timeout_seconds:
            raise ValueError("DB_COMMAND_TIMEOUT_SECONDS must exceed DB_STATEMENT_TIMEOUT_SECONDS")
        if self.call_finalization_db_timeout_seconds <= (
            self.db_pool_timeout_seconds + self.db_connect_timeout_seconds + self.db_command_timeout_seconds
        ):
            raise ValueError("CALL_FINALIZATION_DB_TIMEOUT_SECONDS must exceed pool + connect + command deadlines")
        # asyncpg's SQLAlchemy adapter allows 2s for graceful termination before
        # force-closing; leave that allowance after a command-limited rollback.
        if self.db_cleanup_timeout_seconds < self.db_command_timeout_seconds + 2:
            raise ValueError("DB_CLEANUP_TIMEOUT_SECONDS must cover command timeout plus 2s termination")
        if self.api_provider_capacity_mode == "enforce" and any(value is None for value in (
            self.api_provider_rpm, self.api_provider_tpm, self.api_provider_output_token_reserve
        )):
            raise ValueError("API provider enforcement requires explicit RPM, TPM, and output token cap")
        if (self.chat_rest_short_concurrency + self.chat_history_lookup_concurrency
                + self.chat_finalization_http_concurrency > self.chat_rest_http_max_connections):
            raise ValueError("finite REST lane totals must fit CHAT_REST_HTTP_MAX_CONNECTIONS")
        # There is no execution lane any more. The fixed loops are bounded by
        # their own task count, their remote calls by the REST lanes, and their
        # database stages by the ceiling below: a consumer holds a connection
        # only during its DB stage. What must hold is that the background ceiling
        # is usable and still leaves requests room in the same pool. It is a
        # ceiling on background occupancy, not a reservation for either role.
        if self.api_process_role == "combined" and not (
            1 <= self.db_background_max_connections
            < self.db_pool_size + self.db_max_overflow
        ):
            raise ValueError(
                "DB_BACKGROUND_MAX_CONNECTIONS must be at least 1 and stay below "
                "the pool total so requests can still use the pool"
            )
        if self.terms_consent_version < 1:
            raise ValueError("TERMS_CONSENT_VERSION must be greater than zero")
        positive_chat_stream_limits = {
            "CHAT_STREAM_MAX_FRAME_BYTES": self.chat_stream_max_frame_bytes,
            "CHAT_STREAM_MAX_CONCURRENT_STREAMS": self.chat_stream_max_concurrent_streams,
            "CHAT_STREAM_HTTP_MAX_CONNECTIONS": self.chat_stream_http_max_connections,
            "CHAT_STREAM_HTTP_MAX_KEEPALIVE_CONNECTIONS": self.chat_stream_http_max_keepalive_connections,
        }
        for name, value in positive_chat_stream_limits.items():
            if value <= 0:
                raise ValueError(f"{name} must be greater than zero")

        if (
            self.chat_stream_http_max_keepalive_connections
            > self.chat_stream_http_max_connections
        ):
            raise ValueError(
                "CHAT_STREAM_HTTP_MAX_KEEPALIVE_CONNECTIONS must be less than or equal to "
                "CHAT_STREAM_HTTP_MAX_CONNECTIONS"
            )

        if self.chat_stream_http_max_connections < self.chat_stream_max_concurrent_streams:
            raise ValueError(
                "CHAT_STREAM_HTTP_MAX_CONNECTIONS must be at least "
                "CHAT_STREAM_MAX_CONCURRENT_STREAMS"
            )

        # 하나만 채워 두면 결제할 때 401 이나 "다른 상점" 으로 알게 된다. 부팅 때 잡는다.
        if bool(self.portone_api_secret.strip()) != bool(self.portone_store_id.strip()):
            raise ValueError(
                "PORTONE_API_SECRET and PORTONE_STORE_ID must be set together"
            )
        # 통신판매업자 표시정보가 덜 채워졌다고 서버 전체를 죽이지 않는다. 포트원
        # 시크릿은 본인인증에도 필요하기 때문이다. 대신 ``commerce_ready`` 가 결제
        # 라우트와 워커를 닫고, 약관 생성기는 미완성 유료 약관의 발행을 계속 거부한다.
        # 성인 게이트만 켜고 본인인증 라우트가 닫혀 있으면, 인증할 길 없이 모든
        # 결제가 막힌다. 그 조합은 설정 실수다 — 부팅에서 잡는다.
        if self.payment_adult_required and not self.portone_identity_enabled:
            raise ValueError(
                "PAYMENT_ADULT_REQUIRED needs PORTONE_API_SECRET and "
                "PORTONE_IDENTITY_CHANNEL_KEY so members can actually verify"
            )
        unknown = set(self.legal_ai_provider_names) - LEGAL_AI_PROVIDER_NAMES
        if unknown:
            raise ValueError(
                "LEGAL_AI_PROVIDERS has unknown names: " + ", ".join(sorted(unknown))
            )
        # 무료 Gemini Developer API 는 입력·출력이 제품 개선에 사용될 수 있고,
        # 현재 약관상 API Client 를 18세 미만 대상으로 제공할 수도 없다. 운영에서
        # 소비자 대화를 보내면서 이 차이를 묵시적으로 넘기지 않는다.
        #
        # 여기서는 이 프로세스가 직접 부르는 호출(통화 클립 선택)만 본다. 다른 서비스가
        # 쓰는 Gemini 의 조건은 약관을 동결할 때(scripts.publish_legal_v2) 확인한다.
        calls_gemini = (
            self.clip_pick_enabled
            and self.clip_pick_llm_provider == "gemini"
            and bool(self.gemini_api_key)
        )
        if (
            not self.debug
            and calls_gemini
            and self.gemini_data_use_mode != "paid"
        ):
            raise ValueError(
                "production Gemini use requires GEMINI_DATA_USE_MODE=paid"
            )
        if self.jwt_refresh_ttl_days * 24 * 60 <= self.jwt_expire_minutes:
            raise ValueError("JWT_REFRESH_TTL_DAYS must outlive JWT_EXPIRE_MINUTES")
        if self.chat_rest_http_max_keepalive_connections > self.chat_rest_http_max_connections:
            raise ValueError(
                "CHAT_REST_HTTP_MAX_KEEPALIVE_CONNECTIONS must not exceed "
                "CHAT_REST_HTTP_MAX_CONNECTIONS"
            )
        if self.portone_http_max_keepalive_connections > self.portone_http_max_connections:
            raise ValueError(
                "PORTONE_HTTP_MAX_KEEPALIVE_CONNECTIONS must not exceed "
                "PORTONE_HTTP_MAX_CONNECTIONS"
            )
        if self.payment_worker_backoff_base_seconds > self.payment_worker_backoff_max_seconds:
            raise ValueError(
                "PAYMENT_WORKER_BACKOFF_BASE_SECONDS must not exceed "
                "PAYMENT_WORKER_BACKOFF_MAX_SECONDS"
            )
        if self.payment_provider_call_lease_seconds <= max(
            self.portone_timeout_seconds, 2 * self.paypal_timeout_seconds
        ):
            raise ValueError(
                "PAYMENT_PROVIDER_CALL_LEASE_SECONDS must exceed PORTONE_TIMEOUT_SECONDS "
                "and 2 x PAYPAL_TIMEOUT_SECONDS"
            )
        email_worst_case = self.payment_email_max_attempts * (
            self.payment_email_connect_timeout_seconds
            + self.payment_email_read_timeout_seconds
        )
        if email_worst_case >= self.payment_worker_lease_seconds:
            raise ValueError(
                "payment email attempts x (connect + read timeout) must stay below "
                "PAYMENT_WORKER_LEASE_SECONDS"
            )
        for phase_limit in (self.chat_stream_max_preparing_requests, self.chat_stream_max_active_streams):
            if phase_limit is not None and phase_limit > self.chat_stream_max_concurrent_streams:
                raise ValueError("stream phase capacity exceeds total request capacity")

        if self.debug:
            return self

        if self.jwt_secret == DEV_JWT_SECRET or len(self.jwt_secret) < MIN_JWT_SECRET_LENGTH:
            raise ValueError(
                "JWT_SECRET must be a unique value with at least 32 characters in production"
            )

        if not self.allowed_host_list:
            raise ValueError("ALLOWED_HOSTS must be set in production")

        # 허용 목록이 없으면 클라이언트가 보낸 redirect_uri 를 그대로 카카오에 넘기게 된다.
        if self.kakao_rest_api_key.strip() and not self.kakao_allowed_redirect_uri_set:
            raise ValueError(
                "KAKAO_ALLOWED_REDIRECT_URIS must be set in production when "
                "KAKAO_REST_API_KEY is set"
            )

        # 비우면 스토리지 직접 URL 로 폴백하는데, 버킷이 비공개면 API 는 200 에 그 URL 을
        # 담아 돌려주고 앱에서만 미디어가 403 으로 안 나온다. 부팅에서 잡는다.
        if self.aws_s3_bucket.strip() and not self.cdn_base_url.strip():
            raise ValueError("CDN_BASE_URL must be set in production when AWS_S3_BUCKET is set")

        # 서명 키가 없으면 원본 주소가 서명 없이 나간다. CDN 이 서명을 요구하는 환경에서는 전부
        # 403 이고, 요구하지 않는 환경에서는 원본이 주소만으로 열린다 — 어느 쪽이든 부팅에서 잡는다.
        if self.aws_s3_bucket.strip() and not (
            self.media_signing_key_id.strip()
            and self.media_signing_private_key.get_secret_value().strip()
        ):
            raise ValueError(
                "MEDIA_SIGNING_KEY_ID and MEDIA_SIGNING_PRIVATE_KEY must be set in production "
                "when AWS_S3_BUCKET is set"
            )

        # 캐시가 서명 주소를 들고 있는 시간이 서명의 최소 유효 시간보다 짧아야 한다.
        if self.call_clips_cache_seconds >= self.media_signing_window_seconds:
            raise ValueError("CALL_CLIPS_CACHE_SECONDS must be below MEDIA_SIGNING_WINDOW_SECONDS")

        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
