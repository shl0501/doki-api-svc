-- ============================================================================
-- dokilabs 데이터베이스 스키마 DDL (PostgreSQL)
-- ============================================================================
-- 생성 근거 : app/models/ SQLAlchemy 메타데이터에서 자동 생성 (alembic head: 009_erd_v2)
-- 생성 일자 : 2026-07-07
-- 테이블 수 : 26개
-- 주의      : 이 파일은 참조 문서다. 실제 스키마 반영은 alembic 마이그레이션
--             (`uv run alembic upgrade head`)으로 수행하고, 이 문서는 재생성한다.
-- 시점 주의 : 앞부분 ERD v2 DDL은 009 시점 스냅샷에 멈춰 있고, 뒤쪽에는 059 이후 일부
--             마이그레이션 addendum만 덧붙어 있다. 아래 `voice` 표와 `character.voice_id
--             BIGINT NOT NULL` FK는 옛 모양이다 — `voice` 표는 060_character_voice_uuid에서
--             지워졌고, 093_character_voice_language부터 `character.voice_id`는 nullable
--             BIGINT FK → `character_voice`(묶음)이며 언어별 voice-svc Voice UUID는
--             `character_voice_language`에 있다(ADR-0025).
--             현재 컬럼은 app/models/와 alembic 마이그레이션을 본다.
-- 순환 FK   : chatting_room.last_chatting_id ↔ chatting_history.chatting_room_id가
--             상호 참조하므로 이 파일을 그대로 실행하려면 둘 중 하나의 FK를
--             ALTER TABLE로 분리해야 한다 (alembic 006은 이를 처리함).
-- 설계 스펙 : docs/superpowers/specs/2026-07-07-erd-design.md (v2.1)
-- 다이어그램: docs/erd-diagram.html · 테이블 명세: docs/erd.html
-- ============================================================================


-- ────────────────────── 회원 ──────────────────────
-- status: 'active' | 'guest' | 'deleted' — 게스트는 별도 테이블 없이 값 규약으로 식별
-- Stage C: 계정 언어는 nullable preferred_locale 하나에 저장하며 content_locale API 필드는 계산한다.
CREATE TABLE member (
	id BIGSERIAL NOT NULL,
	nickname VARCHAR(255),
	status VARCHAR(50),
	preferred_locale VARCHAR(10),
	CONSTRAINT ck_member_preferred_locale CHECK (preferred_locale IS NULL OR preferred_locale IN ('ko-KR', 'en-US', 'ja-JP', 'hi-IN', 'es-ES', 'zh-HK')),
	PRIMARY KEY (id)
);

CREATE TABLE member_auth (
	id BIGSERIAL NOT NULL,
	member_id BIGINT NOT NULL,
	username VARCHAR(255),
	password VARCHAR(255) NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_member_auth_member_id UNIQUE (member_id),
	FOREIGN KEY(member_id) REFERENCES member (id) ON DELETE CASCADE
);
CREATE INDEX ix_member_auth_member_id ON member_auth (member_id);

CREATE TABLE member_social_auth (
	id BIGSERIAL NOT NULL,
	member_id BIGINT NOT NULL,
	social_account VARCHAR(255),
	social_type VARCHAR(50) NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(member_id) REFERENCES member (id) ON DELETE CASCADE
);
CREATE INDEX ix_member_social_auth_member_id ON member_social_auth (member_id);

CREATE TABLE member_device (
	id BIGSERIAL NOT NULL,
	member_id BIGINT NOT NULL,
	fcm_token VARCHAR(512),
	device_type VARCHAR(50),
	PRIMARY KEY (id),
	FOREIGN KEY(member_id) REFERENCES member (id) ON DELETE CASCADE
);
CREATE INDEX ix_member_device_member_id ON member_device (member_id);

-- Last OS push permission reported by an app installation; independent of FCM token.
CREATE TABLE member_notification_permission (
	installation_id VARCHAR(36) NOT NULL,
	member_id BIGINT NOT NULL,
	platform VARCHAR(10) NOT NULL,
	permission_status VARCHAR(20) NOT NULL,
	first_reported_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	last_reported_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (installation_id),
	FOREIGN KEY(member_id) REFERENCES member (id) ON DELETE CASCADE
);
CREATE INDEX ix_member_notification_permission_member_id ON member_notification_permission (member_id);
CREATE INDEX ix_member_notification_permission_last_reported_at ON member_notification_permission (last_reported_at);

-- 회원별 현재 동의 상태. 철회·재동의 감사 원본은 member_consent_history에 누적
CREATE TABLE member_consent (
	id BIGSERIAL NOT NULL,
	member_id BIGINT NOT NULL,
	terms_version INTEGER,
	terms_locale VARCHAR(20),
	terms_jurisdiction VARCHAR(16),
	required_terms_agreed_at TIMESTAMP WITH TIME ZONE,
	marketing_opt_in BOOLEAN DEFAULT false NOT NULL,
	marketing_updated_at TIMESTAMP WITH TIME ZONE,
	last_source VARCHAR(16) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_member_consent_member_id UNIQUE (member_id),
	CONSTRAINT ck_member_consent_terms_version_positive CHECK (terms_version IS NULL OR terms_version > 0),
	CONSTRAINT ck_member_consent_source CHECK (last_source IN ('ios', 'android', 'web')),
	FOREIGN KEY(member_id) REFERENCES member (id) ON DELETE CASCADE
);
CREATE INDEX ix_member_consent_member_id ON member_consent (member_id);

CREATE TABLE member_consent_history (
	id BIGSERIAL NOT NULL,
	member_id BIGINT NOT NULL,
	event_type VARCHAR(32) NOT NULL,
	terms_version INTEGER,
	terms_locale VARCHAR(20),
	terms_jurisdiction VARCHAR(16),
	marketing_opt_in BOOLEAN NOT NULL,
	source VARCHAR(16) NOT NULL,
	occurred_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT ck_member_consent_history_event_type CHECK (event_type IN ('terms_accepted', 'marketing_opted_in', 'marketing_opted_out')),
	CONSTRAINT ck_member_consent_history_terms_version_positive CHECK (terms_version IS NULL OR terms_version > 0),
	CONSTRAINT ck_member_consent_history_source CHECK (source IN ('ios', 'android', 'web')),
	FOREIGN KEY(member_id) REFERENCES member (id) ON DELETE CASCADE
);
CREATE INDEX ix_member_consent_history_member_id ON member_consent_history (member_id);
CREATE INDEX ix_member_consent_history_occurred_at ON member_consent_history (occurred_at);

-- 결제·구독·본인인증 요청마다 실제로 제시한 문서 묶음을 append-only로 보존한다.
CREATE TABLE action_consent (
	id BIGSERIAL NOT NULL,
	member_id BIGINT NOT NULL,
	action VARCHAR(32) NOT NULL,
	request_id VARCHAR(255) NOT NULL,
	document_versions JSON NOT NULL,
	locale VARCHAR(20) DEFAULT 'ko-KR' NOT NULL,
	jurisdiction VARCHAR(16) DEFAULT 'KR' NOT NULL,
	source VARCHAR(16) NOT NULL,
	occurred_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_action_consent_request UNIQUE (member_id, action, request_id),
	CONSTRAINT ck_action_consent_action CHECK (action IN ('payment', 'subscription', 'identity_verification')),
	CONSTRAINT ck_action_consent_source CHECK (source IN ('ios', 'android', 'web')),
	FOREIGN KEY(member_id) REFERENCES member (id) ON DELETE CASCADE
);
CREATE INDEX ix_action_consent_member_id ON action_consent (member_id);
CREATE INDEX ix_action_consent_occurred_at ON action_consent (occurred_at);

-- 게시된 약관 본문은 수정하지 않고 개정마다 새 행을 추가한다.
CREATE TABLE terms_document (
	id BIGSERIAL NOT NULL,
	doc_key VARCHAR(50) NOT NULL,
	version SMALLINT DEFAULT 1 NOT NULL,
	locale VARCHAR(20) DEFAULT 'ko-KR' NOT NULL,
	jurisdiction VARCHAR(16) DEFAULT 'KR' NOT NULL,
	consent_version SMALLINT DEFAULT 1 NOT NULL,
	title VARCHAR(200) NOT NULL,
	body TEXT NOT NULL,
	is_required BOOLEAN DEFAULT true NOT NULL,
	effective_at DATE NOT NULL,
	retired_at DATE,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_terms_doc_version_locale_region UNIQUE (doc_key, version, locale, jurisdiction),
	CONSTRAINT ck_terms_document_version_positive CHECK (version > 0),
	CONSTRAINT ck_terms_document_consent_version_positive CHECK (consent_version > 0)
);
CREATE INDEX ix_terms_document_doc_key ON terms_document (doc_key);
CREATE INDEX ix_terms_document_locale ON terms_document (locale);
CREATE INDEX ix_terms_document_jurisdiction ON terms_document (jurisdiction);

-- 리프레시 토큰 세션 (해시만 저장). 게스트 세션도 동일 테이블
CREATE TABLE auth_session (
	id BIGSERIAL NOT NULL,
	member_id BIGINT NOT NULL,
	refresh_token_hash VARCHAR(255) NOT NULL,
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(member_id) REFERENCES member (id) ON DELETE CASCADE
);
CREATE INDEX ix_auth_session_expires_at ON auth_session (expires_at);
CREATE INDEX ix_auth_session_member_id ON auth_session (member_id);
CREATE UNIQUE INDEX ix_auth_session_refresh_token_hash ON auth_session (refresh_token_hash);


-- ────────────────────── 미디어 ──────────────────────
CREATE TABLE voice (
	id SERIAL NOT NULL,
	description TEXT,
	PRIMARY KEY (id)
);

CREATE TABLE media (
	id BIGSERIAL NOT NULL,
	media_type VARCHAR(50) NOT NULL,
	status VARCHAR(50),
	PRIMARY KEY (id)
);

CREATE TABLE file_store (
	id BIGSERIAL NOT NULL,
	media_id BIGINT NOT NULL,
	variant_type VARCHAR(100),
	key VARCHAR(512),
	description TEXT,
	size_byte BIGINT NOT NULL,
	width INTEGER,
	height INTEGER,
	length INTEGER,
	PRIMARY KEY (id),
	FOREIGN KEY(media_id) REFERENCES media (id) ON DELETE CASCADE
);
CREATE INDEX ix_file_store_media_id ON file_store (media_id);


-- ────────────────────── 캐릭터 ──────────────────────
CREATE TABLE character (
	id BIGSERIAL NOT NULL,
	voice_id BIGINT NOT NULL,
	name VARCHAR(255),
	handle VARCHAR(100),
	total_follower INTEGER,
	introduce TEXT,
	is_online BOOLEAN DEFAULT 'false' NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(voice_id) REFERENCES voice (id),
	UNIQUE (handle)
);
CREATE INDEX ix_character_voice_id ON character (voice_id);

CREATE TABLE member_character (
	id BIGSERIAL NOT NULL,
	character_id BIGINT NOT NULL,
	member_id BIGINT NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(character_id) REFERENCES character (id) ON DELETE CASCADE,
	FOREIGN KEY(member_id) REFERENCES member (id) ON DELETE CASCADE
);
CREATE INDEX ix_member_character_character_id ON member_character (character_id);
CREATE INDEX ix_member_character_member_id ON member_character (member_id);

CREATE TABLE character_follow (
	id BIGSERIAL NOT NULL,
	member_id BIGINT NOT NULL,
	character_id BIGINT NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_character_follow_member_character UNIQUE (member_id, character_id),
	FOREIGN KEY(member_id) REFERENCES member (id) ON DELETE CASCADE,
	FOREIGN KEY(character_id) REFERENCES character (id) ON DELETE CASCADE
);
CREATE INDEX ix_character_follow_character_id ON character_follow (character_id);
CREATE INDEX ix_character_follow_member_id ON character_follow (member_id);

-- usage_type: 'avatar' | 'banner' | 'profile_video' — 프로필 고정 슬롯
CREATE TABLE character_media (
	id BIGSERIAL NOT NULL,
	character_id BIGINT NOT NULL,
	media_id BIGINT NOT NULL,
	usage_type VARCHAR(100) NOT NULL,
	content_order INTEGER,
	PRIMARY KEY (id),
	FOREIGN KEY(character_id) REFERENCES character (id) ON DELETE CASCADE,
	FOREIGN KEY(media_id) REFERENCES media (id) ON DELETE CASCADE
);
CREATE INDEX ix_character_media_character_id ON character_media (character_id);
CREATE INDEX ix_character_media_media_id ON character_media (media_id);


-- ────────────────────── 채팅·영상통화 ──────────────────────
CREATE TABLE chatting_room (
	id BIGSERIAL NOT NULL,
	member_character_id BIGINT NOT NULL,
	member_id BIGINT NOT NULL,
	character_id BIGINT NOT NULL,
	last_chatting_id BIGINT,
	is_pinned BOOLEAN NOT NULL DEFAULT FALSE,
	notifications_muted BOOLEAN NOT NULL DEFAULT FALSE,
	hidden_at TIMESTAMPTZ,
	PRIMARY KEY (id),
	FOREIGN KEY(member_character_id) REFERENCES member_character (id) ON DELETE CASCADE,
	FOREIGN KEY(member_id) REFERENCES member (id) ON DELETE CASCADE,
	FOREIGN KEY(character_id) REFERENCES character (id) ON DELETE CASCADE,
	FOREIGN KEY(last_chatting_id) REFERENCES chatting_history (id) ON DELETE SET NULL
);
CREATE INDEX ix_chatting_room_character_id ON chatting_room (character_id);
CREATE INDEX ix_chatting_room_last_chatting_id ON chatting_room (last_chatting_id);
CREATE INDEX ix_chatting_room_member_character_id ON chatting_room (member_character_id);
CREATE INDEX ix_chatting_room_member_id ON chatting_room (member_id);

-- 채팅+영상통화 공용 로그. sender_type: 'user'|'character'|'system', message_type: 'text'|'call_start'|'call_end' (통화 구분선 마커)
CREATE TABLE chatting_history (
	id BIGSERIAL NOT NULL,
	chatting_room_id BIGINT NOT NULL,
	video_chatting_id BIGINT,
	content TEXT,
	sender_type VARCHAR(50),
	message_type VARCHAR(50),
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(chatting_room_id) REFERENCES chatting_room (id) ON DELETE CASCADE,
	FOREIGN KEY(video_chatting_id) REFERENCES video_chatting (id) ON DELETE SET NULL
);
CREATE INDEX ix_chatting_history_chatting_room_id ON chatting_history (chatting_room_id);
CREATE INDEX ix_chatting_history_room_created ON chatting_history (chatting_room_id, created_at);
CREATE INDEX ix_chatting_history_video_chatting_id ON chatting_history (video_chatting_id);

CREATE TABLE chatting_media (
	id BIGSERIAL NOT NULL,
	media_id BIGINT NOT NULL,
	chatting_history_id BIGINT NOT NULL,
	content_order INTEGER,
	PRIMARY KEY (id),
	FOREIGN KEY(media_id) REFERENCES media (id) ON DELETE CASCADE,
	FOREIGN KEY(chatting_history_id) REFERENCES chatting_history (id) ON DELETE CASCADE
);
CREATE INDEX ix_chatting_media_chatting_history_id ON chatting_media (chatting_history_id);
CREATE INDEX ix_chatting_media_media_id ON chatting_media (media_id);

-- status: 'requested' | 'active' | 'ended' | 'declined' — requested=수신 통화 배너
CREATE TABLE video_chatting (
	id BIGSERIAL NOT NULL,
	member_character_id BIGINT NOT NULL,
	character_id BIGINT NOT NULL,
	member_id BIGINT NOT NULL,
	started_at TIMESTAMP WITH TIME ZONE,
	ended_at TIMESTAMP WITH TIME ZONE,
	status VARCHAR(20),
	PRIMARY KEY (id),
	FOREIGN KEY(member_character_id) REFERENCES member_character (id) ON DELETE CASCADE,
	FOREIGN KEY(character_id) REFERENCES character (id) ON DELETE CASCADE,
	FOREIGN KEY(member_id) REFERENCES member (id) ON DELETE CASCADE
);
CREATE INDEX ix_video_chatting_character_id ON video_chatting (character_id);
CREATE INDEX ix_video_chatting_member_character_id ON video_chatting (member_character_id);
CREATE INDEX ix_video_chatting_member_id ON video_chatting (member_id);


-- ────────────────────── 쇼츠 ──────────────────────
-- like_count/comment_count는 비정규 캐시 (원본은 shorts_like, 댓글 테이블은 2차)
CREATE TABLE shorts (
	id BIGSERIAL NOT NULL,
	character_id BIGINT NOT NULL,
	media_id BIGINT NOT NULL,
	sort_order INTEGER DEFAULT '0' NOT NULL,
	access_tier VARCHAR(20) DEFAULT 'free' NOT NULL,
	unlock_cost INTEGER,
	caption TEXT,
	sound VARCHAR(255),
	like_count INTEGER DEFAULT '0' NOT NULL,
	comment_count INTEGER DEFAULT '0' NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(character_id) REFERENCES character (id) ON DELETE CASCADE,
	FOREIGN KEY(media_id) REFERENCES media (id) ON DELETE CASCADE
);
CREATE INDEX ix_shorts_character_id ON shorts (character_id);
CREATE INDEX ix_shorts_media_id ON shorts (media_id);

CREATE TABLE shorts_like (
	id BIGSERIAL NOT NULL,
	member_id BIGINT NOT NULL,
	shorts_id BIGINT NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_shorts_like_member_shorts UNIQUE (member_id, shorts_id),
	FOREIGN KEY(member_id) REFERENCES member (id) ON DELETE CASCADE,
	FOREIGN KEY(shorts_id) REFERENCES shorts (id) ON DELETE CASCADE
);
CREATE INDEX ix_shorts_like_member_id ON shorts_like (member_id);
CREATE INDEX ix_shorts_like_shorts_id ON shorts_like (shorts_id);


-- ────────────────────── 갤러리 ──────────────────────
-- 프로필 하단 인스타그램 게시글형 사진첩 — 1행 = 게시글 1개
CREATE TABLE gallery (
	id BIGSERIAL NOT NULL,
	character_id BIGINT NOT NULL,
	access_tier VARCHAR(20) DEFAULT 'free' NOT NULL,
	unlock_cost INTEGER,
	caption TEXT,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(character_id) REFERENCES character (id) ON DELETE CASCADE
);
CREATE INDEX ix_gallery_character_id ON gallery (character_id);

CREATE TABLE gallery_media (
	id BIGSERIAL NOT NULL,
	gallery_id BIGINT NOT NULL,
	media_id BIGINT NOT NULL,
	content_order INTEGER,
	PRIMARY KEY (id),
	FOREIGN KEY(gallery_id) REFERENCES gallery (id) ON DELETE CASCADE,
	FOREIGN KEY(media_id) REFERENCES media (id) ON DELETE CASCADE
);
CREATE INDEX ix_gallery_media_gallery_id ON gallery_media (gallery_id);
CREATE INDEX ix_gallery_media_media_id ON gallery_media (media_id);

CREATE TABLE gallery_like (
	id BIGSERIAL NOT NULL,
	gallery_id BIGINT NOT NULL,
	member_id BIGINT NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(gallery_id) REFERENCES gallery (id) ON DELETE CASCADE,
	FOREIGN KEY(member_id) REFERENCES member (id) ON DELETE CASCADE
);
CREATE INDEX ix_gallery_like_gallery_id ON gallery_like (gallery_id);
CREATE INDEX ix_gallery_like_member_id ON gallery_like (member_id);


-- ────────────────────── 크레딧·결제 ──────────────────────
CREATE TABLE credit_package (
	id BIGSERIAL NOT NULL,
	paid_credit INTEGER,
	bonus_credit INTEGER,
	price INTEGER,
	PRIMARY KEY (id)
);

CREATE TABLE user_credit (
	id BIGSERIAL NOT NULL,
	user_id BIGINT NOT NULL,
	paid_credit INTEGER DEFAULT 0 NOT NULL,
	free_credit INTEGER DEFAULT 0 NOT NULL,
	total_credit INTEGER DEFAULT 0 NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_user_credit_user UNIQUE (user_id),
	CONSTRAINT ck_user_credit_nonnegative CHECK (paid_credit >= 0 AND free_credit >= 0 AND total_credit >= 0),
	CONSTRAINT ck_user_credit_total_matches CHECK (total_credit = paid_credit + free_credit),
	FOREIGN KEY(user_id) REFERENCES member (id) ON DELETE CASCADE
);
CREATE INDEX ix_user_credit_user_id ON user_credit (user_id);

CREATE TABLE credit_lot (
	id BIGSERIAL NOT NULL,
	user_credit_id BIGINT NOT NULL,
	credit_type VARCHAR(50) NOT NULL,
	initial_amount INTEGER NOT NULL,
	remaining_amount INTEGER NOT NULL,
	expires_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (id),
	CONSTRAINT ck_credit_lot_type CHECK (credit_type IN ('paid','free')),
	CONSTRAINT ck_credit_lot_amounts CHECK (initial_amount >= 0 AND remaining_amount >= 0 AND remaining_amount <= initial_amount),
	FOREIGN KEY(user_credit_id) REFERENCES user_credit (id) ON DELETE CASCADE
);
CREATE INDEX ix_credit_lot_user_credit_id ON credit_lot (user_credit_id);

CREATE TABLE credit_history (
	id BIGSERIAL NOT NULL,
	member_id BIGINT NOT NULL,
	user_credit_id BIGINT NOT NULL,
	transaction_type VARCHAR(50),
	change_amount INTEGER,
	paid_amount INTEGER,
	free_amount INTEGER,
	paid_balance_after INTEGER,
	free_balance_after INTEGER,
	reason VARCHAR(255),
	reference_type VARCHAR(50),
	reference_id BIGINT,
	idempotency_key VARCHAR(100),
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(member_id) REFERENCES member (id) ON DELETE CASCADE,
	FOREIGN KEY(user_credit_id) REFERENCES user_credit (id) ON DELETE CASCADE
);
CREATE INDEX ix_credit_history_member_id ON credit_history (member_id);
CREATE INDEX ix_credit_history_user_credit_id ON credit_history (user_credit_id);
CREATE UNIQUE INDEX uq_credit_history_member_idempotency ON credit_history (member_id, idempotency_key);

-- migration 082: 원장 한 행이 어느 적립 lot을 움직였는지 추적한다.
CREATE TABLE credit_lot_movement (
	id BIGSERIAL PRIMARY KEY,
	credit_history_id BIGINT NOT NULL REFERENCES credit_history(id) ON DELETE CASCADE,
	credit_lot_id BIGINT NOT NULL REFERENCES credit_lot(id) ON DELETE RESTRICT,
	amount_delta INTEGER NOT NULL CHECK (amount_delta <> 0),
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT uq_credit_lot_movement UNIQUE (credit_history_id, credit_lot_id)
);

-- 판매 가격은 콘텐츠(shorts.unlock_cost)가 아니라 product가 정본이다.
CREATE TABLE product (
	id BIGSERIAL PRIMARY KEY,
	code VARCHAR(100) NOT NULL UNIQUE,
	product_type VARCHAR(30) DEFAULT 'shorts' NOT NULL,
	name VARCHAR(200) NOT NULL,
	credit_price INTEGER NOT NULL CHECK (credit_price > 0),
	price_version INTEGER DEFAULT 1 NOT NULL CHECK (price_version > 0),
	is_active BOOLEAN DEFAULT true NOT NULL,
	available_from TIMESTAMP WITH TIME ZONE,
	available_to TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT ck_product_sale_window CHECK (available_to IS NULL OR available_from IS NULL OR available_to > available_from)
);

CREATE TABLE product_shorts (
	id BIGSERIAL PRIMARY KEY,
	product_id BIGINT NOT NULL REFERENCES product(id) ON DELETE CASCADE,
	shorts_id BIGINT NOT NULL REFERENCES shorts(id) ON DELETE CASCADE,
	is_primary_offer BOOLEAN DEFAULT true NOT NULL,
	CONSTRAINT uq_product_shorts_pair UNIQUE (product_id, shorts_id)
);
CREATE UNIQUE INDEX uq_product_shorts_primary_offer ON product_shorts(shorts_id) WHERE is_primary_offer;

CREATE TABLE member_product_purchase (
	id BIGSERIAL PRIMARY KEY,
	member_id BIGINT NOT NULL REFERENCES member(id) ON DELETE CASCADE,
	product_id BIGINT NOT NULL REFERENCES product(id),
	credit_history_id BIGINT NOT NULL UNIQUE REFERENCES credit_history(id),
	idempotency_key VARCHAR(64) NOT NULL,
	status VARCHAR(20) DEFAULT 'COMPLETED' NOT NULL CHECK (status IN ('COMPLETED','REFUNDED')),
	product_code VARCHAR(100) NOT NULL,
	product_name VARCHAR(200) NOT NULL,
	credit_price INTEGER NOT NULL CHECK (credit_price > 0),
	price_version INTEGER NOT NULL CHECK (price_version > 0),
	spent_paid_credit INTEGER DEFAULT 0 NOT NULL,
	spent_free_credit INTEGER DEFAULT 0 NOT NULL,
	purchased_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	refunded_at TIMESTAMP WITH TIME ZONE,
	CONSTRAINT uq_purchase_member_idempotency UNIQUE (member_id, idempotency_key),
	CONSTRAINT ck_purchase_spent_credit CHECK (spent_paid_credit >= 0 AND spent_free_credit >= 0),
	CONSTRAINT ck_purchase_spent_matches_price CHECK (spent_paid_credit + spent_free_credit = credit_price)
);

CREATE TABLE member_shorts_entitlement (
	id BIGSERIAL PRIMARY KEY,
	member_id BIGINT NOT NULL REFERENCES member(id) ON DELETE CASCADE,
	shorts_id BIGINT NOT NULL REFERENCES shorts(id) ON DELETE CASCADE,
	purchase_id BIGINT NOT NULL REFERENCES member_product_purchase(id) ON DELETE CASCADE,
	granted_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	revoked_at TIMESTAMP WITH TIME ZONE,
	CONSTRAINT uq_member_shorts_entitlement UNIQUE (member_id, shorts_id)
);

-- provider_payment_id = IAP 트랜잭션 ID (UNIQUE 권장 — 중복 영수증 409 근거)
CREATE TABLE payment (
	id BIGSERIAL NOT NULL,
	member_id BIGINT,
	credit_package_id BIGINT NOT NULL,
	order_no VARCHAR(100),
	provider VARCHAR(50),
	provider_payment_id VARCHAR(255),
	status VARCHAR(50),
	currency VARCHAR(10),
	amount NUMERIC(12, 2),
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(member_id) REFERENCES member (id) ON DELETE SET NULL,
	FOREIGN KEY(credit_package_id) REFERENCES credit_package (id)
);
CREATE INDEX ix_payment_credit_package_id ON payment (credit_package_id);
CREATE INDEX ix_payment_member_id ON payment (member_id);


-- Durable finalization addendum (2026-09-07, migration 059).
-- The preceding ERD v2 snapshot is historical. These additions assume the schema
-- through migration 058; Alembic migrations remain the executable schema authority.
-- Runtime rows are excluded from content seed. This binding is internal only.
CREATE TABLE chat_run_finalization (
	run_id VARCHAR(128) NOT NULL,
	member_id BIGINT NOT NULL,
	character_id BIGINT NOT NULL,
	chapter_uid UUID NOT NULL,
	affinity_base JSONB,
	state VARCHAR(16) DEFAULT 'idle' NOT NULL,
	force_finalize BOOLEAN DEFAULT 'false' NOT NULL,
	close_without_settlement BOOLEAN DEFAULT 'false' NOT NULL,
	request_version INTEGER DEFAULT '0' NOT NULL,
	claimed_version INTEGER,
	requested_turn_no INTEGER,
	attempt_count INTEGER DEFAULT '0' NOT NULL,
	failure_count INTEGER DEFAULT '0' NOT NULL,
	available_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	lease_token UUID,
	lease_until TIMESTAMP WITH TIME ZONE,
	last_error_code VARCHAR(64),
	settlement JSONB,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	completed_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (run_id),
	CONSTRAINT ck_chat_run_finalization_state CHECK (state IN ('idle','pending','running','succeeded')),
	CONSTRAINT ck_chat_run_finalization_counters CHECK (request_version >= 0 AND attempt_count >= 0 AND failure_count >= 0 AND (claimed_version IS NULL OR claimed_version >= 0)),
	CONSTRAINT ck_chat_run_finalization_lease CHECK (state != 'running' OR (lease_token IS NOT NULL AND lease_until IS NOT NULL AND claimed_version IS NOT NULL)),
	FOREIGN KEY(member_id) REFERENCES member (id) ON DELETE CASCADE,
	FOREIGN KEY(character_id) REFERENCES character (id) ON DELETE CASCADE
);
CREATE INDEX ix_chat_run_finalization_due ON chat_run_finalization (state, available_at, run_id);
CREATE INDEX ix_chat_run_finalization_lease ON chat_run_finalization (state, lease_until);
CREATE INDEX ix_chat_run_finalization_pair ON chat_run_finalization (member_id, character_id, state);
-- Finalization failure cap (2026-11-02, migration 167).
ALTER TABLE chat_run_finalization ADD COLUMN first_failed_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE chat_run_finalization ADD COLUMN cap_failure_count INTEGER DEFAULT '0' NOT NULL;
ALTER TABLE chat_run_finalization ADD COLUMN closed_reason VARCHAR(64);
CREATE TABLE call_finalization_intent (
	session_idempotency_key VARCHAR(64),
	session_request JSONB,
	session_requested_at TIMESTAMP WITH TIME ZONE,
	session_available_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	session_claim_token UUID,
	session_claim_until TIMESTAMP WITH TIME ZONE,
	session_attempt_count INTEGER DEFAULT '0' NOT NULL,
	session_failure_count INTEGER DEFAULT '0' NOT NULL,
	session_last_error_code VARCHAR(64),
	end_reason VARCHAR(32),
	call_id BIGINT NOT NULL,
	run_id VARCHAR(128),
	end_requested_at TIMESTAMP WITH TIME ZONE,
	completed_at TIMESTAMP WITH TIME ZONE,
	call_end_history_id BIGINT,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (call_id),
	CONSTRAINT ck_call_session_counters CHECK (session_attempt_count >= 0 AND session_failure_count >= 0),
	CONSTRAINT ck_call_session_request CHECK ((session_idempotency_key IS NULL) = (session_request IS NULL)),
	CONSTRAINT ck_call_session_requested CHECK (session_requested_at IS NULL OR session_request IS NOT NULL),
	CONSTRAINT ck_call_session_lease CHECK ((session_claim_token IS NULL) = (session_claim_until IS NULL)),
	CONSTRAINT ck_call_session_claim_request CHECK (session_claim_token IS NULL OR session_requested_at IS NOT NULL),
	CONSTRAINT ck_call_end_reason CHECK (end_reason IS NULL OR end_reason IN ('USER_END','ABANDONED_REENTRY')),
	UNIQUE (session_idempotency_key),
	FOREIGN KEY(call_id) REFERENCES video_chatting (id) ON DELETE CASCADE,
	UNIQUE (run_id),
	FOREIGN KEY(run_id) REFERENCES chat_run_finalization (run_id),
	FOREIGN KEY(call_end_history_id) REFERENCES chatting_history (id) ON DELETE SET NULL
);
CREATE INDEX ix_call_session_due ON call_finalization_intent (session_available_at, call_id);
ALTER TABLE chat_stream_turn ADD COLUMN video_chatting_id BIGINT;
ALTER TABLE chat_stream_turn ADD CONSTRAINT fk_chat_stream_turn_video_chatting
    FOREIGN KEY (video_chatting_id) REFERENCES video_chatting(id) ON DELETE SET NULL;
CREATE INDEX ix_chat_stream_turn_video_chatting_id ON chat_stream_turn(video_chatting_id);

-- Chat-owned history references (2026-09-08, migration 060).
-- Existing rows retain their bodies; new streaming rows store references only.
ALTER TABLE chat_stream_turn ADD COLUMN user_message_fingerprint VARCHAR(64);
ALTER TABLE chatting_history ADD COLUMN chat_stream_turn_id VARCHAR(36);
ALTER TABLE chatting_history ADD COLUMN chat_segment_index SMALLINT;
ALTER TABLE chatting_history ADD CONSTRAINT fk_chatting_history_stream_turn
    FOREIGN KEY (chat_stream_turn_id) REFERENCES chat_stream_turn(id) ON DELETE CASCADE;
ALTER TABLE chatting_history ADD CONSTRAINT uq_chatting_history_stream_turn_segment
    UNIQUE (chat_stream_turn_id, chat_segment_index);
ALTER TABLE chatting_history ADD CONSTRAINT ck_chatting_history_stream_reference CHECK (
    (chat_stream_turn_id IS NULL AND chat_segment_index IS NULL) OR
    (chat_stream_turn_id IS NOT NULL AND chat_segment_index IS NOT NULL
     AND content IS NULL AND sender_type IS NOT NULL AND message_type IS NOT NULL
     AND message_type = 'text' AND
     ((chat_segment_index = -1 AND sender_type = 'user') OR
      (chat_segment_index >= 0 AND sender_type = 'character')))
);

-- 062 stage consolidation: current definitions; preceding DDL is historical.

-- 093 special-action content flags: legacy actions remain alongside character_clip.
ALTER TABLE character_action
	ADD COLUMN access_tier VARCHAR(20) DEFAULT 'free' NOT NULL,
	ADD COLUMN audience_rating VARCHAR(10) DEFAULT 'ALL' NOT NULL,
	ADD COLUMN action_category VARCHAR(20),
	ADD CONSTRAINT ck_character_action_access_tier
		CHECK (access_tier IN ('free','paid')),
	ADD CONSTRAINT ck_character_action_audience_rating
		CHECK (audience_rating IN ('ALL','ADULT')),
	ADD CONSTRAINT ck_character_action_action_category
		CHECK (action_category IN ('aegyo','touch','sexy','private'));

CREATE TABLE character_stage (
	id BIGSERIAL NOT NULL,
	stage_uid UUID NOT NULL,
	character_id BIGINT NOT NULL,
	stage_no SMALLINT NOT NULL,
	mode VARCHAR(20) NOT NULL,
	entry_relationship_stage VARCHAR(20) NOT NULL,
	display_name VARCHAR(100),
	title VARCHAR(200),
	intro_story TEXT,
	goal TEXT,
	turn_limit SMALLINT,
	appearance_note TEXT,
	unlock_rule TEXT,
	stage_slug TEXT,
	chat_content_revision VARCHAR(200),
	synced_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_character_stage_no UNIQUE (character_id, stage_no),
	CONSTRAINT uq_character_stage_character_id UNIQUE (character_id, id),
	CONSTRAINT uq_character_stage_uid UNIQUE (stage_uid),
	CONSTRAINT ck_character_stage_no CHECK (stage_no >= 1),
	CONSTRAINT ck_character_stage_mode CHECK (mode IN ('MISSION','FREE_CHAT')),
	CONSTRAINT ck_character_stage_entry_relationship CHECK (entry_relationship_stage IN ('STRANGER','ACQUAINTANCE','FLIRTING','DATING')),
	CONSTRAINT ck_character_stage_turn_limit CHECK (turn_limit IS NULL OR turn_limit >= 1),
	CONSTRAINT ck_character_stage_mode_contract CHECK ((mode = 'FREE_CHAT') = (turn_limit IS NULL)),
	FOREIGN KEY(character_id) REFERENCES character (id) ON DELETE CASCADE
)

;


CREATE TABLE character_clip (
	id BIGSERIAL NOT NULL,
	character_stage_id BIGINT NOT NULL,
	media_id BIGINT NOT NULL,
	clip_key VARCHAR(100) NOT NULL,
	generation VARCHAR(20) DEFAULT 'v1' NOT NULL,
	title VARCHAR(200),
	description TEXT,
	mood VARCHAR(20),
	use_when TEXT,
	pick_role VARCHAR(20),
	status VARCHAR(20) DEFAULT 'draft' NOT NULL,
	access_tier VARCHAR(20) DEFAULT 'free' NOT NULL,
	audience_rating VARCHAR(10) DEFAULT 'ALL' NOT NULL,
	action_category VARCHAR(20),
	source VARCHAR(30),
	meta JSONB,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_character_clip_key_generation UNIQUE (character_stage_id, clip_key, generation),
	CONSTRAINT ck_character_clip_access_tier CHECK (access_tier IN ('free','paid')),
	CONSTRAINT ck_character_clip_audience_rating CHECK (audience_rating IN ('ALL','ADULT')),
	CONSTRAINT ck_character_clip_action_category CHECK (action_category IN ('aegyo','touch','sexy','private')),
	FOREIGN KEY(character_stage_id) REFERENCES character_stage (id) ON DELETE RESTRICT,
	FOREIGN KEY(media_id) REFERENCES media (id) ON DELETE CASCADE
)

;
CREATE INDEX ix_character_clip_media_id ON character_clip (media_id);
CREATE INDEX ix_character_clip_stage_status ON character_clip (character_stage_id, status);

-- 097 paid special-action permanent ownership. Exactly one asset FK is populated;
-- credit_history preserves the atomic spend and this row preserves the purchase snapshot.
CREATE TABLE member_special_clip_entitlement (
	id BIGSERIAL NOT NULL,
	member_id BIGINT NOT NULL,
	character_clip_id BIGINT,
	character_action_id BIGINT,
	credit_history_id BIGINT NOT NULL,
	idempotency_key VARCHAR(64) NOT NULL,
	credit_price INTEGER NOT NULL,
	spent_paid_credit INTEGER NOT NULL,
	spent_free_credit INTEGER NOT NULL,
	granted_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (credit_history_id),
	CONSTRAINT uq_special_clip_entitlement_member_idempotency
		UNIQUE (member_id, idempotency_key),
	CONSTRAINT ck_special_clip_entitlement_one_asset CHECK (
		(character_clip_id IS NOT NULL AND character_action_id IS NULL) OR
		(character_clip_id IS NULL AND character_action_id IS NOT NULL)),
	CONSTRAINT ck_special_clip_entitlement_price CHECK (credit_price > 0),
	CONSTRAINT ck_special_clip_entitlement_spent_nonnegative CHECK (
		spent_paid_credit >= 0 AND spent_free_credit >= 0),
	CONSTRAINT ck_special_clip_entitlement_spent_matches_price CHECK (
		spent_paid_credit + spent_free_credit = credit_price),
	FOREIGN KEY(member_id) REFERENCES member (id) ON DELETE CASCADE,
	FOREIGN KEY(character_clip_id) REFERENCES character_clip (id) ON DELETE CASCADE,
	FOREIGN KEY(character_action_id) REFERENCES character_action (id) ON DELETE CASCADE,
	FOREIGN KEY(credit_history_id) REFERENCES credit_history (id) ON DELETE RESTRICT
);
CREATE INDEX ix_member_special_clip_entitlement_member_id
	ON member_special_clip_entitlement (member_id);
CREATE UNIQUE INDEX uq_special_clip_entitlement_clip
	ON member_special_clip_entitlement (member_id, character_clip_id)
	WHERE character_clip_id IS NOT NULL;
CREATE UNIQUE INDEX uq_special_clip_entitlement_action
	ON member_special_clip_entitlement (member_id, character_action_id)
	WHERE character_action_id IS NOT NULL;

INSERT INTO app_config (key, value) VALUES ('price.call_action_cost', '10')
	ON CONFLICT (key) DO NOTHING;

-- 099_app_config_settings_store: app_config 를 운영 설정 저장소로 쓴다(ADR-0026).
-- 새 행의 값은 alembic/versions/099_app_config_settings_store.py 를 본다 — 환경변수였던
-- 세 값은 migration 실행 시점의 환경변수에서 옮겨 오므로 여기 고정값으로 적지 않는다.
ALTER TABLE app_config ADD COLUMN is_public BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE app_config ADD COLUMN description TEXT;
ALTER TABLE app_config ADD COLUMN updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now();
UPDATE app_config SET is_public = true WHERE key = 'price.call_action_cost';

CREATE TABLE character_media (
	id BIGSERIAL NOT NULL,
	character_id BIGINT NOT NULL,
	media_id BIGINT NOT NULL,
	usage_type VARCHAR(100) NOT NULL,
	content_order INTEGER,
	character_stage_id BIGINT,
	PRIMARY KEY (id),
	CONSTRAINT fk_character_media_stage_owner FOREIGN KEY(character_id, character_stage_id) REFERENCES character_stage (character_id, id) ON DELETE RESTRICT,
	CONSTRAINT ck_character_media_stage_scope CHECK ((usage_type IN ('stage_preview','stage_photo','stage_success','stage_fail')) = (character_stage_id IS NOT NULL)),
	FOREIGN KEY(character_id) REFERENCES character (id) ON DELETE CASCADE,
	FOREIGN KEY(media_id) REFERENCES media (id) ON DELETE CASCADE
)

;
CREATE INDEX ix_character_media_character_stage_id ON character_media (character_stage_id);
CREATE INDEX ix_character_media_media_id ON character_media (media_id);
CREATE INDEX ix_character_media_character_id ON character_media (character_id);

CREATE TABLE character_stage_intro_page (
	id BIGSERIAL NOT NULL,
	character_stage_id BIGINT NOT NULL,
	page_no SMALLINT NOT NULL,
	title TEXT NOT NULL,
	body TEXT,
	image_url TEXT,
	PRIMARY KEY (id),
	CONSTRAINT uq_stage_intro_page UNIQUE (character_stage_id, page_no),
	FOREIGN KEY(character_stage_id) REFERENCES character_stage (id) ON DELETE RESTRICT
)

;


-- Interactive stage intro panels: migrations 088, 106 and 107.

CREATE TABLE character_stage_intro_panel (
	id BIGSERIAL NOT NULL,
	character_stage_id BIGINT NOT NULL,
	locale VARCHAR(5) DEFAULT 'ko' NOT NULL,
	panel_no SMALLINT NOT NULL,
	panel_type VARCHAR(20) NOT NULL,
	text TEXT,
	image_url TEXT,
	choices JSONB,
	presentation JSONB,
	label VARCHAR(200),
	action_text VARCHAR(100),
	PRIMARY KEY (id),
	CONSTRAINT uq_stage_intro_panel UNIQUE (character_stage_id, locale, panel_no),
	CONSTRAINT ck_stage_intro_panel_locale CHECK (locale IN ('ko','en','ja','hi','es','yue')),
	CONSTRAINT ck_stage_intro_panel_no CHECK (panel_no >= 1),
	CONSTRAINT ck_stage_intro_panel_type CHECK (panel_type IN ('MONOLOGUE','PHOTO','TRANSITION','MESSAGE','CHOICE','ARRIVAL')),
	CONSTRAINT ck_stage_intro_panel_image_scope CHECK ((panel_type = 'PHOTO') = (image_url IS NOT NULL)),
	CONSTRAINT ck_stage_intro_panel_text_required CHECK (panel_type = 'PHOTO' OR text IS NOT NULL),
	CONSTRAINT ck_stage_intro_panel_choices_scope CHECK ((panel_type = 'CHOICE') = (choices IS NOT NULL)),
	CONSTRAINT ck_stage_intro_panel_action_scope CHECK ((panel_type = 'ARRIVAL') = (action_text IS NOT NULL)),
	FOREIGN KEY(character_stage_id) REFERENCES character_stage (id) ON DELETE RESTRICT
)

;
CREATE INDEX ix_character_stage_intro_panel_character_stage_id ON character_stage_intro_panel (character_stage_id);

-- Per-locale profile card: migration 108. tags: migration 133.

CREATE TABLE character_profile_card (
	id BIGSERIAL NOT NULL,
	character_id BIGINT NOT NULL,
	locale VARCHAR(5) DEFAULT 'ko' NOT NULL,
	name VARCHAR(255),
	tagline VARCHAR(200),
	description TEXT,
	job VARCHAR(100),
	hobby VARCHAR(255),
	likes VARCHAR(255),
	tmi TEXT,
	mbti VARCHAR(4),
	favorite_foods VARCHAR(255),
	favorite_drink VARCHAR(100),
	dislikes VARCHAR(255),
	ideal_date VARCHAR(255),
	everyday_habit VARCHAR(255),
	tmi_items JSONB,
	tags JSONB,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_character_profile_card UNIQUE (character_id, locale),
	CONSTRAINT ck_character_profile_card_locale CHECK (locale IN ('ko','en','ja','hi','es','yue')),
	CONSTRAINT ck_character_profile_card_tags CHECK (tags IS NULL OR CASE WHEN jsonb_typeof(tags) = 'array' THEN jsonb_array_length(tags) <= 4 AND NOT jsonb_path_exists(tags, '$[*] ? (@.type() != "string")') AND NOT jsonb_path_exists(tags, '$[*] ? (!(@ like_regex "^[^#]{1,12}$" && @ like_regex "[^[:space:]]"))') ELSE false END),
	FOREIGN KEY(character_id) REFERENCES character (id) ON DELETE CASCADE
)

;

CREATE TABLE member_stage_settlement (
	id BIGSERIAL NOT NULL,
	member_id BIGINT NOT NULL,
	character_id BIGINT NOT NULL,
	stage_uid UUID NOT NULL,
	run_id TEXT NOT NULL,
	outcome VARCHAR(8) NOT NULL,
	axes JSONB,
	applied_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_member_stage_settlement_run UNIQUE (run_id),
	CONSTRAINT ck_member_stage_settlement_outcome CHECK (outcome IN ('PASS','FAIL')),
	FOREIGN KEY(member_id) REFERENCES member (id) ON DELETE CASCADE,
	FOREIGN KEY(character_id) REFERENCES character (id) ON DELETE CASCADE
)

;
CREATE INDEX idx_member_stage_settlement_pair ON member_stage_settlement (member_id, character_id, stage_uid);
CREATE INDEX ix_member_stage_settlement_member_id ON member_stage_settlement (member_id);

-- Durable Chat reference reconciliation (2026-09-09, migration 065).
-- Existing unfinished rows are immediately due. Claims are fenced by the paired
-- token/lease columns. The downgrade is intentionally blocked until claims have
-- drained and all readers can tolerate removal of this recovery state.
ALTER TABLE chat_stream_turn
    ADD COLUMN reconcile_available_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL;
ALTER TABLE chat_stream_turn ADD COLUMN reconcile_claim_token UUID;
ALTER TABLE chat_stream_turn ADD COLUMN reconcile_lease_until TIMESTAMP WITH TIME ZONE;
ALTER TABLE chat_stream_turn
    ADD COLUMN reconcile_miss_count INTEGER DEFAULT '0' NOT NULL;
ALTER TABLE chat_stream_turn ADD CONSTRAINT ck_chat_stream_turn_reconcile_misses
    CHECK (reconcile_miss_count >= 0);
ALTER TABLE chat_stream_turn ADD CONSTRAINT ck_chat_stream_turn_reconcile_lease
    CHECK ((reconcile_claim_token IS NULL) = (reconcile_lease_until IS NULL));
CREATE INDEX ix_chat_stream_turn_pair_unfinished
    ON chat_stream_turn (member_id, character_id)
    WHERE status IN ('pending', 'streaming');
CREATE INDEX ix_chat_stream_turn_pair_due
    ON chat_stream_turn
    (member_id, character_id, status, reconcile_available_at, id);
CREATE INDEX ix_chat_stream_turn_run_due
    ON chat_stream_turn
    (chat_svc_run_id, status, reconcile_available_at, id);

-- Durable lifecycle delivery/application/ACK (migration 070).
-- Downgrade is forbidden until all saved operations have been acknowledged.
ALTER TABLE chat_run_finalization
    ADD COLUMN lifecycle_operation_id VARCHAR(128),
    ADD COLUMN lifecycle_command_kind VARCHAR(32),
    ADD COLUMN lifecycle_request JSONB,
    ADD COLUMN lifecycle_dispatched_at TIMESTAMPTZ,
    ADD COLUMN lifecycle_result_digest VARCHAR(64),
    ADD COLUMN lifecycle_applied_at TIMESTAMPTZ,
    ADD COLUMN lifecycle_ack_pending_token UUID,
    ADD COLUMN lifecycle_acknowledged_at TIMESTAMPTZ,
    ADD CONSTRAINT uq_chat_run_finalization_lifecycle_operation_id
        UNIQUE (lifecycle_operation_id);
CREATE INDEX ix_lifecycle_delivery_due ON chat_run_finalization (available_at, run_id)
    WHERE state IN ('pending','running') AND lifecycle_dispatched_at IS NULL;
CREATE INDEX ix_lifecycle_unacknowledged ON chat_run_finalization (run_id)
    WHERE lifecycle_operation_id IS NOT NULL AND lifecycle_acknowledged_at IS NULL;

-- Received completion inbox (migration 076). Proof survives local deferral and
-- restart; business application compacts payload and retains ACK identity.
ALTER TABLE chat_run_finalization
    ADD COLUMN lifecycle_completion_payload JSONB,
    ADD COLUMN lifecycle_received_at TIMESTAMPTZ;
CREATE INDEX ix_lifecycle_completion_inbox ON chat_run_finalization (state, available_at, run_id)
    WHERE lifecycle_completion_payload IS NOT NULL;

-- Canonical generation receipts (migration 071). Apply/history and ACK intent
-- commit together. Retain identity rows after ACK; only metadata payload compacts.
CREATE TABLE chat_run_event_receipt (
    event_id VARCHAR(128) PRIMARY KEY,
    run_id VARCHAR(128) NOT NULL,
    job_id VARCHAR(128),
    attempt BIGINT,
    terminal_event_id VARCHAR(128),
    state_version BIGINT NOT NULL,
    turn_no BIGINT,
    digest VARCHAR(64) NOT NULL,
    schema_version BIGINT NOT NULL,
    state VARCHAR(16) NOT NULL,
    payload JSONB,
    applied_at TIMESTAMPTZ,
    ack_pending BOOLEAN DEFAULT false NOT NULL,
    claim_token VARCHAR(128),
    claim_until TIMESTAMPTZ,
    next_due TIMESTAMPTZ DEFAULT now() NOT NULL,
    error_code VARCHAR(64),
    CONSTRAINT uq_run_event_generation UNIQUE(job_id, attempt, terminal_event_id),
    CONSTRAINT ck_run_event_state CHECK (state IN ('deferred','applied','quarantined')),
    CONSTRAINT ck_run_event_ack_ended CHECK (NOT ack_pending OR state IN ('applied','quarantined')),
    CONSTRAINT ck_run_event_claim_pair CHECK ((claim_token IS NULL) = (claim_until IS NULL))
);
CREATE INDEX ix_run_event_ack_due ON chat_run_event_receipt(ack_pending, next_due);
CREATE INDEX ix_run_event_apply_due ON chat_run_event_receipt(state, next_due);
CREATE INDEX ix_run_event_run_turn ON chat_run_event_receipt(run_id, turn_no);

-- 072: A committed failure consumed this dialogue turn and cannot be retried.
ALTER TABLE chat_stream_turn ADD COLUMN committed_turn_no BIGINT;

-- 073: latest complete Chat state and contiguous applied committed dialogue.
CREATE TABLE chat_run_control_projection (
    run_id VARCHAR(128) PRIMARY KEY REFERENCES chat_run_finalization(run_id) ON DELETE CASCADE,
    state_version BIGINT NOT NULL, state_digest VARCHAR(64) NOT NULL,
    admission_closed BOOLEAN NOT NULL, status VARCHAR(16) NOT NULL,
    turn_limit BIGINT, used_turns BIGINT NOT NULL, assessed_through_turn BIGINT NOT NULL,
    cutoff_turn BIGINT, content_ref VARCHAR(128) NOT NULL,
    applied_through_turn BIGINT NOT NULL DEFAULT 0,
    CONSTRAINT ck_run_control_counters CHECK (state_version >= 0 AND used_turns >= 0 AND assessed_through_turn >= 0 AND applied_through_turn >= 0),
    CONSTRAINT ck_run_control_status CHECK (status IN ('ACTIVE','RESOLVING','COMPLETED','ABANDONED'))
);
CREATE INDEX ix_chat_stream_turn_run_committed ON chat_stream_turn(chat_svc_run_id, committed_turn_no);
CREATE UNIQUE INDEX uq_run_event_state_version ON chat_run_event_receipt(run_id, state_version) WHERE job_id IS NULL;

-- 074: bounded receipt recovery; no historical DML in migration.
ALTER TABLE chat_stream_turn ADD COLUMN recovery_owner_version INTEGER;
ALTER TABLE chat_stream_turn ADD CONSTRAINT ck_chat_turn_recovery_owner CHECK (recovery_owner_version IS NULL OR recovery_owner_version = 1);
ALTER TABLE chat_stream_turn ADD COLUMN reconcile_error_code VARCHAR(64);
ALTER TABLE chat_stream_turn ADD COLUMN reconcile_quarantined_at TIMESTAMPTZ;
CREATE INDEX ix_chat_stream_turn_recovery_due ON chat_stream_turn(reconcile_available_at, id)
WHERE reconcile_quarantined_at IS NULL AND status IN ('pending','streaming') AND chat_svc_run_id IS NOT NULL;
CREATE INDEX ix_chat_stream_turn_marker_due ON chat_stream_turn(reconcile_available_at, id)
WHERE reconcile_quarantined_at IS NULL AND status = 'completed' AND committed_turn_no IS NULL;
CREATE INDEX ix_chat_stream_turn_owned_due ON chat_stream_turn(reconcile_available_at, id)
WHERE recovery_owner_version = 1 AND reconcile_quarantined_at IS NULL AND (status IN ('pending','streaming') OR (status = 'completed' AND committed_turn_no IS NULL));

-- Schema review fixes (2026-09-14, migrations 077–079).
-- 077: 회원·캐릭터 한 쌍에 방 하나. 이미 중복이 있던 DB 는 (member_id, character_id)
--      별로 최소 id 방을 생존자로 남기고, 이를 참조하는 FK(chatting_history·
--      chat_stream_turn, 둘 다 ON DELETE CASCADE)를 재지정한 뒤 나머지를 지우고
--      생존자의 last_chatting_id 를 병합된 이력 중 최신으로 다시 계산한다.
--      downgrade 는 제약만 떼며 병합으로 지운 방은 돌아오지 않는다.
-- 078: 죽은 정산 기준값 member_character.affinity_base 를 지운다(027 이 만들고 여기서
--      제거). run 의 시작 4축은 chat_run_finalization.affinity_base 하나가 정본이다.
--      downgrade 는 빈 JSONB 컬럼을 되살리며 값은 복원하지 못한다.
-- 079: video_chatting.status 를 타임스탬프에서 백필한 뒤 NOT NULL + CHECK 로 못 박는다.
--      이미 유효한 값(예: 'declined')은 덮지 않는다.
-- 080: 은퇴한 쌍 단위 4축·갱신시각과 run 시작 기준값을 지운다. 027·059가 만든
--      컬럼을 제거하며, downgrade 는 값 없이 컬럼 모양만 되살린다.
ALTER TABLE chatting_room ADD CONSTRAINT uq_chatting_room_member_character
    UNIQUE (member_id, character_id);
ALTER TABLE member_character DROP COLUMN affinity_base;
ALTER TABLE member_character DROP COLUMN affinity_familiarity;
ALTER TABLE member_character DROP COLUMN affinity_trust;
ALTER TABLE member_character DROP COLUMN affinity_comfort;
ALTER TABLE member_character DROP COLUMN affinity_attraction;
ALTER TABLE member_character DROP COLUMN affinity_updated_at;
ALTER TABLE chat_run_finalization DROP COLUMN affinity_base;
ALTER TABLE video_chatting ALTER COLUMN status SET NOT NULL;
ALTER TABLE video_chatting ADD CONSTRAINT ck_video_chatting_status
    CHECK (status IN ('requested', 'active', 'ended', 'declined'));

-- Payment preparation recovery and external side-effect outbox (migration 081).
ALTER TABLE payment ADD COLUMN idempotency_key VARCHAR(64);
ALTER TABLE payment ADD COLUMN expires_at TIMESTAMPTZ;
ALTER TABLE payment ADD COLUMN prepare_attempt_count INTEGER DEFAULT 0 NOT NULL;
ALTER TABLE payment ADD COLUMN prepare_available_at TIMESTAMPTZ;
ALTER TABLE payment ADD COLUMN prepare_claim_token UUID;
ALTER TABLE payment ADD COLUMN prepare_claim_until TIMESTAMPTZ;
ALTER TABLE payment ADD COLUMN prepare_last_error_code VARCHAR(64);
ALTER TABLE payment ADD COLUMN portone_pre_registered_at TIMESTAMPTZ;
CREATE UNIQUE INDEX uq_payment_member_idempotency_key
    ON payment(member_id, idempotency_key);
CREATE INDEX ix_payment_prepare_due ON payment(prepare_available_at, id);

CREATE TABLE outbox_event (
    id BIGSERIAL PRIMARY KEY,
    event_type VARCHAR(100) NOT NULL,
    aggregate_type VARCHAR(50) NOT NULL,
    aggregate_id BIGINT NOT NULL,
    deduplication_key VARCHAR(200) NOT NULL,
    payload JSON NOT NULL,
    status VARCHAR(20) DEFAULT 'PENDING' NOT NULL,
    attempts INTEGER DEFAULT 0 NOT NULL,
    available_at TIMESTAMPTZ DEFAULT now() NOT NULL,
    lease_token UUID,
    locked_at TIMESTAMPTZ,
    locked_until TIMESTAMPTZ,
    last_error TEXT,
    provider_message_id VARCHAR(255),
    created_at TIMESTAMPTZ DEFAULT now() NOT NULL,
    delivered_at TIMESTAMPTZ,
    CONSTRAINT uq_outbox_event_deduplication_key UNIQUE(deduplication_key),
    CONSTRAINT ck_outbox_event_status
        CHECK (status IN ('PENDING','PROCESSING','SENT','DEAD')),
    CONSTRAINT ck_outbox_event_attempts CHECK (attempts >= 0),
    CONSTRAINT ck_outbox_event_lease CHECK (
        (lease_token IS NULL AND locked_until IS NULL) OR
        (lease_token IS NOT NULL AND locked_until IS NOT NULL)
    )
);
CREATE INDEX ix_outbox_event_due ON outbox_event(status, available_at, id);
CREATE INDEX ix_outbox_event_expired_lease ON outbox_event(status, locked_until, id);

-- Binary character audience rating (migration 084).
ALTER TABLE character ADD COLUMN audience_rating VARCHAR(10) DEFAULT 'ALL' NOT NULL;
ALTER TABLE character ADD CONSTRAINT ck_character_audience_rating
    CHECK (audience_rating IN ('ALL','ADULT'));

-- Morning Call Addendum (migration 098). 실제 적용은 Alembic으로 수행한다.

CREATE TABLE morning_call_schedule (
	id BIGSERIAL NOT NULL,
	member_id BIGINT NOT NULL,
	character_id BIGINT NOT NULL,
	minute_of_day INTEGER NOT NULL,
	timezone VARCHAR(64) NOT NULL,
	weekdays_mask INTEGER NOT NULL,
	enabled BOOLEAN NOT NULL,
	revision INTEGER NOT NULL,
	next_fire_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_morning_call_schedule_pair UNIQUE (member_id, character_id),
	CONSTRAINT ck_morning_call_time CHECK (minute_of_day BETWEEN 0 AND 1439),
	CONSTRAINT ck_morning_call_weekdays CHECK (weekdays_mask BETWEEN 1 AND 127),
	CONSTRAINT ck_morning_call_revision CHECK (revision > 0),
	CONSTRAINT ck_morning_call_next CHECK (NOT enabled OR next_fire_at IS NOT NULL),
	FOREIGN KEY(member_id) REFERENCES member (id) ON DELETE CASCADE,
	FOREIGN KEY(character_id) REFERENCES character (id) ON DELETE CASCADE
);

CREATE INDEX ix_morning_call_due ON morning_call_schedule (next_fire_at, id) WHERE enabled;

CREATE TABLE morning_call_occurrence (
	id BIGSERIAL NOT NULL,
	schedule_id BIGINT NOT NULL,
	schedule_revision INTEGER NOT NULL,
	scheduled_at TIMESTAMP WITH TIME ZONE NOT NULL,
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
	status VARCHAR(20) NOT NULL,
	call_id BIGINT,
	accepted_at TIMESTAMP WITH TIME ZONE,
	received_at TIMESTAMP WITH TIME ZONE,
	resumed BOOLEAN NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_morning_call_occurrence UNIQUE (schedule_id, scheduled_at),
	CONSTRAINT ck_morning_call_occurrence_status CHECK (status IN ('pending','accepted','declined','cancelled','expired','no_devices')),
	CONSTRAINT ck_morning_call_expiration CHECK (expires_at > scheduled_at),
	FOREIGN KEY(schedule_id) REFERENCES morning_call_schedule (id) ON DELETE CASCADE,
	FOREIGN KEY(call_id) REFERENCES video_chatting (id) ON DELETE SET NULL
);

CREATE INDEX ix_morning_call_expiry ON morning_call_occurrence (status, expires_at, id);

CREATE INDEX ix_morning_call_occurrence_schedule_id ON morning_call_occurrence (schedule_id);

CREATE INDEX ix_outbox_event_type_due ON outbox_event (event_type, status, available_at, id);

CREATE INDEX ix_outbox_event_type_lease ON outbox_event (event_type, status, locked_until, id);

-- Payment preparation has a single entry: the request path (migration 156).
ALTER TABLE payment DROP COLUMN prepare_available_at;
DROP INDEX ix_payment_prepare_due;
CREATE INDEX ix_payment_preparing_expiry ON payment (expires_at, id) WHERE status = 'PREPARING';

-- Payment provider-call columns under their general name, step 1 of 4 (migration 161).
-- The prepare_* columns stay until step 4; code writes both.
ALTER TABLE payment ADD COLUMN provider_call_attempts INTEGER DEFAULT 0 NOT NULL;
ALTER TABLE payment ADD COLUMN provider_call_holder UUID;
ALTER TABLE payment ADD COLUMN provider_call_held_until TIMESTAMPTZ;
ALTER TABLE payment ADD COLUMN provider_call_last_error VARCHAR(64);

-- Payment provider-call columns, steps 2-4 in one release (migration 162).
ALTER TABLE payment DROP COLUMN prepare_attempt_count;
ALTER TABLE payment DROP COLUMN prepare_claim_token;
ALTER TABLE payment DROP COLUMN prepare_claim_until;
ALTER TABLE payment DROP COLUMN prepare_last_error_code;

-- Subscription additions (migrations 177-178; existing schema history above is unchanged).

CREATE TABLE member_call_allowance (
	member_id BIGINT NOT NULL,
	plan_code VARCHAR(64) NOT NULL,
	period_reference VARCHAR(255) NOT NULL,
	daily_seconds INTEGER NOT NULL,
	daily_messages INTEGER DEFAULT '0' NOT NULL,
	valid_from TIMESTAMP WITH TIME ZONE NOT NULL,
	valid_until TIMESTAMP WITH TIME ZONE NOT NULL,
	revoked_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (member_id),
	CONSTRAINT ck_call_allowance_daily_seconds CHECK (daily_seconds > 0 AND daily_seconds <= 86400),
	CONSTRAINT ck_call_allowance_period CHECK (valid_until > valid_from),
	FOREIGN KEY(member_id) REFERENCES member (id) ON DELETE CASCADE,
	UNIQUE (period_reference)
)

;

CREATE TABLE call_allowance_debit (
	id VARCHAR(36) NOT NULL,
	member_id BIGINT NOT NULL,
	call_id BIGINT,
	period_reference VARCHAR(255) NOT NULL,
	usage_day DATE NOT NULL,
	seconds INTEGER NOT NULL,
	reserved_from TIMESTAMP WITH TIME ZONE NOT NULL,
	reserved_until TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_call_allowance_slot UNIQUE (call_id, reserved_from),
	CONSTRAINT ck_call_allowance_debit_seconds CHECK (seconds > 0 AND seconds <= 60),
	FOREIGN KEY(member_id) REFERENCES member (id) ON DELETE CASCADE,
	FOREIGN KEY(call_id) REFERENCES video_chatting (id) ON DELETE SET NULL
)

;
CREATE INDEX ix_call_allowance_debit_call_id ON call_allowance_debit (call_id);
CREATE INDEX ix_call_allowance_member_day ON call_allowance_debit (member_id, usage_day);

CREATE TABLE call_credit_consent (
	call_id BIGINT NOT NULL,
	per_minute INTEGER NOT NULL,
	accepted_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (call_id),
	CONSTRAINT ck_call_consent_price CHECK (per_minute > 0),
	FOREIGN KEY(call_id) REFERENCES video_chatting (id) ON DELETE CASCADE
)

;

CREATE TABLE message_allowance_debit (
	key VARCHAR(100) NOT NULL,
	member_id BIGINT NOT NULL,
	usage_day DATE NOT NULL,
	refunded BOOLEAN NOT NULL,
	PRIMARY KEY (key),
	FOREIGN KEY(member_id) REFERENCES member (id) ON DELETE CASCADE
)

;
CREATE INDEX ix_message_allowance_member_day ON message_allowance_debit (member_id, usage_day);

CREATE TABLE subscription_plan (
	product_id VARCHAR(64) NOT NULL,
	title VARCHAR(100) NOT NULL,
	base_plan_id VARCHAR(64) NOT NULL,
	daily_messages INTEGER NOT NULL,
	daily_seconds INTEGER NOT NULL,
	credit_package_id BIGINT NOT NULL,
	sales_enabled BOOLEAN DEFAULT 'false' NOT NULL,
	PRIMARY KEY (product_id),
	CONSTRAINT ck_subscription_messages CHECK (daily_messages > 0 AND daily_messages <= 1000),
	CONSTRAINT ck_subscription_seconds CHECK (daily_seconds > 0 AND daily_seconds <= 86400),
	FOREIGN KEY(credit_package_id) REFERENCES credit_package (id)
)

;

CREATE TABLE subscription_account (
	party_id BIGINT NOT NULL,
	account_id VARCHAR(64) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (party_id),
	FOREIGN KEY(party_id) REFERENCES party (id) ON DELETE CASCADE,
	UNIQUE (account_id)
)

;

CREATE TABLE google_subscription (
	token_key VARCHAR(64) NOT NULL,
	party_id BIGINT NOT NULL,
	purchase_token TEXT NOT NULL,
	product_id VARCHAR(64) NOT NULL,
	state VARCHAR(64) NOT NULL,
	started_at TIMESTAMP WITH TIME ZONE NOT NULL,
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
	checked_at TIMESTAMP WITH TIME ZONE NOT NULL,
	latest_order_key VARCHAR(64),
	auto_renewing BOOLEAN NOT NULL,
	superseded BOOLEAN DEFAULT 'false' NOT NULL,
	acknowledged BOOLEAN DEFAULT 'false' NOT NULL,
	PRIMARY KEY (token_key),
	FOREIGN KEY(party_id) REFERENCES party (id) ON DELETE CASCADE,
	FOREIGN KEY(product_id) REFERENCES subscription_plan (product_id)
)

;
CREATE INDEX ix_google_subscription_party_id ON google_subscription (party_id);
CREATE INDEX ix_google_subscription_checked_at ON google_subscription (checked_at);

CREATE TABLE subscription_period (
	order_key VARCHAR(64) NOT NULL,
	token_key VARCHAR(64) NOT NULL,
	payment_id BIGINT NOT NULL,
	daily_messages INTEGER NOT NULL,
	daily_seconds INTEGER NOT NULL,
	PRIMARY KEY (order_key),
	FOREIGN KEY(token_key) REFERENCES google_subscription (token_key) ON DELETE CASCADE,
	UNIQUE (payment_id),
	FOREIGN KEY(payment_id) REFERENCES payment (id) ON DELETE CASCADE
)

;
CREATE INDEX ix_subscription_period_token_key ON subscription_period (token_key);

CREATE TABLE subscription_voided_order (
	order_key VARCHAR(64) NOT NULL,
	token_key VARCHAR(64) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (order_key)
)

;
CREATE INDEX ix_subscription_voided_order_token_key ON subscription_voided_order (token_key);

CREATE TABLE subscription_terms_acceptance (
	id BIGSERIAL NOT NULL,
	party_id BIGINT NOT NULL,
	product_id VARCHAR(64) NOT NULL,
	terms_document_id BIGINT NOT NULL,
	accepted_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(party_id) REFERENCES party (id) ON DELETE CASCADE,
	FOREIGN KEY(product_id) REFERENCES subscription_plan (product_id),
	FOREIGN KEY(terms_document_id) REFERENCES terms_document (id)
);
CREATE INDEX ix_subscription_terms_acceptance_party_id ON subscription_terms_acceptance (party_id);
