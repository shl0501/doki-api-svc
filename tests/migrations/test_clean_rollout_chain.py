import ast
from pathlib import Path
from runpy import run_path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

ROOT = Path(__file__).parents[2]
VERSIONS = ROOT / "alembic/versions"


def _migration(filename: str) -> dict:
    return run_path(str(VERSIONS / filename))


def _heads() -> list[str]:
    config = Config(ROOT / "alembic.ini")
    config.set_main_option("script_location", str(ROOT / "alembic"))
    return ScriptDirectory.from_config(config).get_heads()


# alembic 의 `alembic_version.version_num` 기본 폭. 리비전 id 가 이보다 길면
# stamp UPDATE 가 `StringDataRightTruncation` 으로 죽는다.
_VERSION_NUM_WIDTH = 32


def test_every_revision_id_fits_the_alembic_version_column():
    """리비전 id 는 `varchar(32)` 를 넘을 수 없다.

    파일 이름은 더 길어도 되지만 id 는 안 된다. 넘으면 lint 도 import 도 통과하고
    **첫 마이그레이션 실행**에서야 죽으므로, 그 전에 여기서 막는다.
    """

    too_long = {
        revision: length
        for revision, length in (
            (_migration(path.name)["revision"], len(_migration(path.name)["revision"]))
            for path in sorted(VERSIONS.glob("*.py"))
        )
        if length > _VERSION_NUM_WIDTH
    }

    assert too_long == {}


def test_admin_chapter_writer_stays_retired():
    root = Path(__file__).resolve().parents[2]
    assert not (root / "app/services/character/chapter_sync.py").exists()
    assert not (root / "tests/services/character/test_chapter_sync.py").exists()


def test_uid_runtime_precedes_moderation_and_member_profile():
    voice_set = _migration("039_voice_set.py")
    uid_runtime = _migration("040_character_uid_runtime.py")
    moderation = _migration("041_moderation.py")
    member_profile = _migration("042_member_profile.py")
    assert voice_set["revision"] == "039_voice_set"
    assert voice_set["down_revision"] == "038_character_catalog"
    assert uid_runtime["revision"] == "040_character_uid_runtime"
    assert uid_runtime["down_revision"] == "039_voice_set"
    assert moderation["revision"] == "041_moderation"
    assert moderation["down_revision"] == "040_character_uid_runtime"
    assert member_profile["revision"] == "042_member_profile"
    assert member_profile["down_revision"] == "041_moderation"


def test_main_migrations_follow_member_profile_without_resume_revision():
    voice_repair = _migration("044_voice_set_repair.py")
    stage_intro = _migration("045_stage_intro.py")
    opening_audio = _migration("046_opening_audio.py")
    member_consent = _migration("047_member_consent.py")
    terms_document = _migration("048_terms_document.py")
    terms_document_retirement = _migration("049_terms_document_retirement.py")
    payment_legal_retention = _migration("050_payment_legal_retention.py")
    notice_config = _migration("051_notice_config.py")
    history_occurrence = _migration("052_chatting_history_occurred_at.py")
    chapter_mode = _migration("052_character_chapter_mode.py")
    cdn_rehost = _migration("053_opening_audio_cdn_rehost.py")
    chat_enabled = _migration("054_character_chat_enabled.py")
    settlement = _migration("055_member_chapter_settlement.py")
    mode_relax = _migration("056_chapter_contract_relax.py")
    drop_opening = _migration("057_drop_stage_opening_columns.py")
    key_prefix = _migration("058_file_store_service_prefix.py")
    finalization = _migration("059_durable_call_finalization.py")
    voice_uuid = _migration("060_character_voice_uuid.py")
    history_references = _migration("061_chat_history_references.py")
    assert voice_repair["revision"] == "044_voice_set_repair"
    assert voice_repair["down_revision"] == "042_member_profile"
    assert stage_intro["revision"] == "045_stage_intro"
    assert stage_intro["down_revision"] == "044_voice_set_repair"
    assert opening_audio["revision"] == "046_opening_audio"
    assert opening_audio["down_revision"] == "045_stage_intro"
    assert member_consent["revision"] == "047_member_consent"
    assert member_consent["down_revision"] == "046_opening_audio"
    assert terms_document["revision"] == "048_terms_document"
    assert terms_document["down_revision"] == "047_member_consent"
    assert terms_document_retirement["revision"] == "049_terms_document_retirement"
    assert terms_document_retirement["down_revision"] == "048_terms_document"
    assert payment_legal_retention["revision"] == "050_payment_legal_retention"
    assert payment_legal_retention["down_revision"] == "049_terms_document_retirement"
    assert notice_config["revision"] == "051_notice_config"
    assert notice_config["down_revision"] == "050_payment_legal_retention"
    assert history_occurrence["revision"] == "052_chatting_history_occurred_at"
    assert history_occurrence["down_revision"] == "051_notice_config"
    assert history_occurrence["depends_on"] is None
    assert chapter_mode["revision"] == "052_character_chapter_mode"
    assert chapter_mode["down_revision"] == "052_chatting_history_occurred_at"
    assert cdn_rehost["revision"] == "053_opening_audio_cdn_rehost"
    assert cdn_rehost["down_revision"] == "052_character_chapter_mode"
    assert chat_enabled["revision"] == "054_character_chat_enabled"
    assert chat_enabled["down_revision"] == "053_opening_audio_cdn_rehost"
    assert settlement["revision"] == "055_member_chapter_settlement"
    assert settlement["down_revision"] == "054_character_chat_enabled"
    assert mode_relax["revision"] == "056_chapter_contract_relax"
    assert mode_relax["down_revision"] == "055_member_chapter_settlement"
    assert drop_opening["revision"] == "057_drop_stage_opening_columns"
    assert drop_opening["down_revision"] == "056_chapter_contract_relax"
    assert key_prefix["revision"] == "058_file_store_service_prefix"
    assert key_prefix["down_revision"] == "057_drop_stage_opening_columns"
    assert finalization["revision"] == "059_durable_call_finalization"
    assert finalization["down_revision"] == "058_file_store_service_prefix"
    assert voice_uuid["revision"] == "060_character_voice_uuid"
    assert voice_uuid["down_revision"] == "059_durable_call_finalization"
    assert history_references["revision"] == "061_chat_history_refs"
    assert history_references["down_revision"] == "060_character_voice_uuid"
    stage = _migration("062_stage_consolidation.py")
    assert stage["down_revision"] == history_references["revision"]
    retries = _migration("063_finalization_retry_state.py")
    sessions = _migration("064_call_session_intent.py")
    assert retries["down_revision"] == stage["revision"]
    assert sessions["down_revision"] == retries["revision"]
    reconciliation = _migration("065_turn_reconcile_schedule.py")
    assert reconciliation["down_revision"] == sessions["revision"]

    # 결제·본인인증·쇼츠 정렬이 065 뒤에 한 줄로 이어진다. 이 단언이 잡는 것은
    # "누가 head 를 갈라놓았는가"다 — 갈래가 둘이면 `alembic upgrade head` 가
    # 어느 쪽으로 갈지 정하지 못하고 멈춘다.
    payment = _migration("066_payment_pg.py")
    consent = _migration("067_consent_source_android.py")
    identity = _migration("068_member_identity.py")
    shorts_order = _migration("069_shorts_sort_order.py")
    assert payment["down_revision"] == reconciliation["revision"]
    assert consent["down_revision"] == payment["revision"]
    assert identity["down_revision"] == consent["revision"]
    assert shorts_order["down_revision"] == identity["revision"]

    # 유료 콘텐츠 표시는 069에서 병렬로 먼저 적용된 로컬 DB가 있어 revision을
    # 다시 쓰지 않는다. 최신 직렬 체인과는 080 merge revision에서 합류한다.
    paid_content = _migration("056_paid_content_flag.py")
    assert paid_content["down_revision"] == shorts_order["revision"]

    assert len(_heads()) == 1, f"head 가 갈라졌다: {_heads()}"
    lifecycle = _migration("070_chat_lifecycle_commands.py")
    assert lifecycle["down_revision"] == shorts_order["revision"]
    receipts = _migration("071_chat_run_event_receipts.py")
    assert receipts["down_revision"] == lifecycle["revision"]
    committed = _migration("072_committed_turn_marker.py")
    assert committed["down_revision"] == receipts["revision"]
    control = _migration("073_run_control_projection.py")
    assert control["down_revision"] == committed["revision"]
    recovery = _migration("074_generation_recovery_due.py")
    assert recovery["down_revision"] == control["revision"]
    cancel_audit = _migration("075_payment_cancel_audit.py")
    assert cancel_audit["down_revision"] == recovery["revision"]
    inbox = _migration("076_lifecycle_completion_inbox.py")
    assert inbox["down_revision"] == cancel_audit["revision"]

    # 스키마 리뷰 지적 1·3·4를 고친 세 리비전이 076 뒤에 한 줄로 이어진다.
    pair_unique = _migration("077_chatting_room_pair_unique.py")
    assert pair_unique["down_revision"] == inbox["revision"]
    affinity_base = _migration("078_drop_member_affinity_base.py")
    assert affinity_base["down_revision"] == pair_unique["revision"]
    video_status = _migration("079_video_chatting_status_check.py")
    assert video_status["down_revision"] == affinity_base["revision"]
    # 은퇴한 4축과 run 기준값 제거를 079 뒤에 잇는다.
    retire_axes = _migration("080_retire_relationship_axes.py")
    assert retire_axes["down_revision"] == video_status["revision"]
    # 챕터 단위 공략도 원장을 080 뒤에 잇는다.
    affinity_ledger = _migration("081_member_character_affinity.py")
    assert affinity_ledger["down_revision"] == retire_axes["revision"]

    paid_merge = _migration("080_merge_paid_content_heads.py")
    assert set(paid_merge["down_revision"]) == {
        affinity_ledger["revision"],
        paid_content["revision"],
    }
    payment_outbox = _migration("081_payment_outbox.py")
    assert payment_outbox["down_revision"] == paid_merge["revision"]
    credit_commerce = _migration("082_credit_commerce.py")
    assert credit_commerce["down_revision"] == payment_outbox["revision"]
    # 재배선 전 DAG 사본으로 082 에 도달한 DB 는 080_retire·081_member_character_affinity
    # 를 건너뛰었다. repair 리비전이 그 누락을 복원하고 head 를 이어 받는다.
    repair = _migration("083_repair_affinity_ledger.py")
    assert repair["down_revision"] == credit_commerce["revision"]
    audience = _migration("084_character_audience_rating.py")
    assert audience["down_revision"] == repair["revision"]
    gallery_cleanup = _migration("085_dev_gallery_cleanup.py")
    assert gallery_cleanup["down_revision"] == audience["revision"]
    media_review_fix = _migration("086_dev_media_review_fix.py")
    assert media_review_fix["down_revision"] == gallery_cleanup["revision"]
    member_locale = _migration("087_member_preferred_locale.py")
    assert member_locale["down_revision"] == media_review_fix["revision"]
    # 웹툰 스테이지 인트로 패널이 087 뒤를 잇는다.
    intro_panels = _migration("088_stage_intro_panels.py")
    assert intro_panels["down_revision"] == member_locale["revision"]
    content_locale = _migration("089_member_content_locale.py")
    assert content_locale["down_revision"] == intro_panels["revision"]
    action_consent = _migration("090_action_consent.py")
    assert action_consent["down_revision"] == content_locale["revision"]
    terms_localization = _migration("091_terms_localization.py")
    consent_region = _migration("092_consent_document_region.py")
    clip_flags = _migration("094_clip_content_flags.py")
    legacy_action_categories = _migration("095_classify_legacy_special_actions.py")
    preferred_locale_ja = _migration("096_member_preferred_locale_ja.py")
    special_clip_entitlement = _migration("097_special_clip_entitlement.py")
    assert terms_localization["down_revision"] == action_consent["revision"]
    assert consent_region["down_revision"] == terms_localization["revision"]
    # 캐릭터 음성의 언어별 묶음(ADR-0025)이 092 뒤를 잇고 head 를 이어 받는다.
    voice_language = _migration("093_character_voice_language.py")
    assert voice_language["down_revision"] == consent_region["revision"]
    assert clip_flags["down_revision"] == voice_language["revision"]
    assert legacy_action_categories["down_revision"] == clip_flags["revision"]
    assert preferred_locale_ja["down_revision"] == legacy_action_categories["revision"]
    assert special_clip_entitlement["down_revision"] == preferred_locale_ja["revision"]
    # 쇼츠·게시글의 항목 단위 이용 등급(웹 전용 성인 콘텐츠 축)이 head 를 이어 받는다.
    item_audience = _migration("098_item_audience_rating.py")
    assert item_audience["down_revision"] == special_clip_entitlement["revision"]
    # 운영 설정 저장소(app_config 공개 구분과 정책 행)가 head 를 이어 받는다.
    settings_store = _migration("099_app_config_settings_store.py")
    assert settings_store["down_revision"] == item_audience["revision"]
    preregister_offer = _migration("100_preregister_offer.py")
    assert preregister_offer["down_revision"] == settings_store["revision"]
    morning_call = _migration("101_morning_call.py")
    assert morning_call["down_revision"] == preregister_offer["revision"]
    # 사전신청 창을 한 번 여는 데이터 리비전이 head 를 이어 받는다.
    enable_preregister = _migration("102_enable_preregister_offer.py")
    assert enable_preregister["down_revision"] == morning_call["revision"]
    paid_credit_expiry = _migration("103_paid_credit_expiry.py")
    assert paid_credit_expiry["down_revision"] == enable_preregister["revision"]
    content_review = _migration("104_dev_content_review_20261004.py")
    assert content_review["down_revision"] == paid_credit_expiry["revision"]
    video_parity = _migration("105_dev_video_parity.py")
    assert video_parity["down_revision"] == content_review["revision"]
    # 만남 전 이야기(선택·도착) → 패널 언어 → 프로필 카드 → 윤채린 등록 순으로 head 를 잇는다.
    interactive_intro = _migration("106_interactive_stage_intro.py")
    assert interactive_intro["down_revision"] == video_parity["revision"]
    panel_locale = _migration("107_stage_intro_panel_locale.py")
    assert panel_locale["down_revision"] == interactive_intro["revision"]
    profile_card = _migration("108_character_profile_card.py")
    assert profile_card["down_revision"] == panel_locale["revision"]
    chaerin = _migration("109_register_yoon_chaerin.py")
    assert chaerin["down_revision"] == profile_card["revision"]
    # 클립마다 고르는 문구·역할을 둔다(세트·캐릭터마다 다르다).
    pick_guide = _migration("110_clip_pick_guide.py")
    assert pick_guide["down_revision"] == chaerin["revision"]
    show_chaerin = _migration("111_dev_show_yoon_chaerin.py")
    assert show_chaerin["down_revision"] == pick_guide["revision"]
    rename = _migration("112_rename_chaerin_to_gyuri.py")
    assert rename["down_revision"] == show_chaerin["revision"]
    hide = _migration("113_hide_yui_and_daeun.py")
    assert hide["down_revision"] == rename["revision"]
    hindi_locale = _migration("114_member_preferred_locale_hi.py")
    assert hindi_locale["down_revision"] == hide["revision"]
    remote_config = _migration("115_remote_config_admin.py")
    assert remote_config["down_revision"] == hindi_locale["revision"]
    harin = _migration("116_register_kang_harin.py")
    assert harin["down_revision"] == remote_config["revision"]
    harin_stadium = _migration("117_harin_stage2_stadium.py")
    assert harin_stadium["down_revision"] == harin["revision"]
    # 해외(PayPal) 결제의 국가→통화 표와 현지 가격 행이 head 를 이어 받는다.
    overseas = _migration("118_overseas_paypal_pricing.py")
    assert overseas["down_revision"] == harin_stadium["revision"]
    # 해외 성인 자기 신고가 그 뒤를 잇는다.
    adult_self_declare = _migration("119_overseas_adult_self_declare.py")
    assert adult_self_declare["down_revision"] == overseas["revision"]
    # 앱 인앱결제(애플·구글) 상품 매핑과 판매 꺼진 패키지가 그 뒤를 잇는다.
    store_iap = _migration("120_store_in_app_purchase.py")
    assert store_iap["down_revision"] == adult_self_declare["revision"]
    # 해외 접속자 무료 스위치가 그 뒤를 잇는다.
    overseas_free = _migration("121_overseas_free.py")
    assert overseas_free["down_revision"] == store_iap["revision"]
    # 안드로이드 인앱결제를 여는 데이터 리비전이 head 를 이어 받는다.
    open_iap = _migration("122_open_store_iap.py")
    assert open_iap["down_revision"] == overseas_free["revision"]
    # 해외(PayPal) 새 패키지 가격이 head 를 이어 받는다.
    overseas_paid = _migration("123_overseas_package_prices.py")
    assert overseas_paid["down_revision"] == open_iap["revision"]
    # 웹 무료 규칙의 하루 상한·0 크레딧 소장 행이 head 를 이어 받는다.
    web_free = _migration("124_web_free_limits.py")
    assert web_free["down_revision"] == overseas_paid["revision"]
    content_locale_hi = _migration("125_content_locale_hi.py")
    assert content_locale_hi["down_revision"] == web_free["revision"]
    han_jiwoo = _migration("126_register_han_jiwoo.py")
    assert han_jiwoo["down_revision"] == content_locale_hi["revision"]
    preferences = _migration("130_chat_room_preferences.py")
    assert preferences["down_revision"] == han_jiwoo["revision"]
    # 미디어 키를 접근 등급 구조로 옮기기 위한 스키마(source_ref·media_relocation)가 그 뒤를 잇는다.
    media_keys = _migration("131_media_access_class_keys.py")
    assert media_keys["down_revision"] == preferences["revision"]
    # 만남 전 이야기의 사진을 미디어에 연결하는 컬럼이 그 뒤를 잇는다.
    story_images = _migration("132_story_image_media.py")
    assert story_images["down_revision"] == media_keys["revision"]
    # 새 간호사 캐릭터의 데이터 등록이 기존 체인을 그대로 이어 받는다.
    seorin = _migration("133_register_yoon_seorin.py")
    assert seorin["down_revision"] == story_images["revision"]
    # 프로필 카드의 언어별 해시태그가 그 뒤를 잇는다.
    profile_tags = _migration("134_profile_card_tags.py")
    assert profile_tags["down_revision"] == seorin["revision"]
    # 내린 캐릭터를 웹에서도 감추는 설정 갱신이 그 뒤를 잇는다.
    hide_retired = _migration("135_hide_retired_on_web.py")
    assert hide_retired["down_revision"] == profile_tags["revision"]
    # 기기 알람으로 울리는 모닝콜 표시(member_device.morning_call_alarms)가 그 뒤를 잇는다.
    device_alarms = _migration("136_device_morning_call_alarms.py")
    assert device_alarms["down_revision"] == hide_retired["revision"]
    # 파일 단위 '앱에서 숨김' 표시 뒤에 계정 언어 contract migration을 별도 릴리스로 잇는다.
    app_hidden = _migration("137_media_app_hidden.py")
    assert app_hidden["down_revision"] == device_alarms["revision"]
    account_locale = _migration("138_drop_member_content_locale.py")
    assert account_locale["down_revision"] == app_hidden["revision"]
    cafe_character = _migration("139_register_jung_daon.py")
    assert cafe_character["down_revision"] == account_locale["revision"]
    # 캐릭터가 먼저 건네는 한마디의 횟수·간격 컬럼과 설정이 그 뒤를 잇는다.
    call_aside = _migration("140_call_aside.py")
    assert call_aside["down_revision"] == cafe_character["revision"]
    # 계정 언어와 저작 콘텐츠 언어에 스페인어가 더해진다.
    spanish = _migration("141_locale_es.py")
    assert spanish["down_revision"] == call_aside["revision"]
    # 특별행동 탭 이름에도 스페인어가 더해진다.
    action_categories_es = _migration("142_action_categories_es.py")
    assert action_categories_es["down_revision"] == spanish["revision"]
    # 사진 패널에 프로필(이름·상태 메시지)이 붙는다.
    photo_profile = _migration("143_stage_intro_panel_profile.py")
    assert photo_profile["down_revision"] == action_categories_es["revision"]
    web_call_activation = _migration("144_activate_web_character_calls.py")
    assert web_call_activation["down_revision"] == photo_profile["revision"]
    call_video_rate = _migration("145_call_video_rate.py")
    assert call_video_rate["down_revision"] == web_call_activation["revision"]
    four_action_tab_labels = _migration("146_four_action_tab_labels.py")
    assert four_action_tab_labels["down_revision"] == call_video_rate["revision"]
    # 통화 크레딧·가입 보너스·private 특별행동 가격(2026-10-21)이 head 를 이어 받는다.
    call_credit_billing = _migration("147_call_credit_billing.py")
    assert call_credit_billing["down_revision"] == four_action_tab_labels["revision"]
    # 채팅방 메시지 가격(2026-10-21)이 head 를 이어 받는다.
    chat_message_credit = _migration("148_chat_message_credit.py")
    assert chat_message_credit["down_revision"] == call_credit_billing["revision"]
    # 안드로이드 성인 콘텐츠·모든 캐릭터·본인인증 스위치(2026-10-21)가 head 를 이어 받는다.
    android_switches = _migration("149_android_content_switches.py")
    assert android_switches["down_revision"] == chat_message_credit["revision"]
    # 캐릭터 7명의 한국어 목소리를 ko base Voice 로(2026-10-22)가 head 를 이어 받는다.
    ko_base_voices = _migration("150_character_ko_base_voices.py")
    assert ko_base_voices["down_revision"] == android_switches["revision"]
    # 앱 안 피드백 보상(2026-10-23)이 head 를 이어 받는다.
    member_feedback = _migration("151_member_feedback.py")
    assert member_feedback["down_revision"] == ko_base_voices["revision"]
    # 피드백 다시 묻기 간격·횟수(2026-10-24)가 head 를 이어 받는다.
    feedback_ask_limit = _migration("152_feedback_ask_limit.py")
    assert feedback_ask_limit["down_revision"] == member_feedback["revision"]
    notification_permission = _migration("153_notification_permission.py")
    assert notification_permission["down_revision"] == feedback_ask_limit["revision"]
    # 쇼츠 원본 7편의 빈 크기 채우기(2026-10-29)가 head 를 이어 받는다.
    shorts_media_size = _migration("154_shorts_media_size.py")
    assert shorts_media_size["down_revision"] == notification_permission["revision"]
    # 같은 일을 dev 의 19금 쇼츠 13편까지 마저 한다(2026-10-29).
    shorts_media_size_adult = _migration("155_shorts_media_size_adult.py")
    assert shorts_media_size_adult["down_revision"] == shorts_media_size["revision"]
    # 결제 준비 입구를 요청 경로 하나로(2026-10-29)가 head 를 이어 받는다.
    payment_prepare_entry = _migration("156_payment_prepare_entry.py")
    assert payment_prepare_entry["down_revision"] == shorts_media_size_adult["revision"]
    # 홈 캐릭터 칩(2026-10-29)이 head 를 이어 받는다.
    character_category = _migration("157_character_category.py")
    assert character_category["down_revision"] == payment_prepare_entry["revision"]
    # 안드로이드 홈 탭 배너·스위치(2026-10-29)가 head 를 이어 받는다.
    home_banner = _migration("158_home_banner.py")
    assert home_banner["down_revision"] == character_category["revision"]
    # 탈퇴 때 크레딧 거래 기록을 회원에서 끊어 남긴다(2026-10-29).
    credit_records_retained = _migration("159_credit_records_retained.py")
    assert credit_records_retained["down_revision"] == home_banner["revision"]
    # 거래 기록은 회원 대신 거래 당사자를 가리킨다(2026-10-30).
    trade_party = _migration("160_trade_party.py")
    assert trade_party["down_revision"] == credit_records_retained["revision"]
    # 결제사 호출 칸의 일반 이름(1/4 단계)이 head 를 이어 받는다.
    provider_call = _migration("161_payment_provider_call.py")
    assert provider_call["down_revision"] == trade_party["revision"]
    # 옛 이름 칸을 지운다(2~4단계를 한 릴리스로, 2026-10-31).
    provider_call_only = _migration("162_payment_provider_call_only.py")
    assert provider_call_only["down_revision"] == provider_call["revision"]
    # 쇼츠 시청 기록·안 본 편 먼저·테스터 스위치(2026-11-02).
    shorts_view = _migration("163_shorts_view.py")
    assert shorts_view["down_revision"] == provider_call_only["revision"]
    # 사진을 쇼츠·게시물에서 내린다(2026-11-02).
    hide_photos = _migration("164_hide_photo_shorts_posts.py")
    assert hide_photos["down_revision"] == shorts_view["revision"]
    # 홈 순위·오늘의 만남 스위치(2026-11-02).
    home_rank = _migration("165_home_rank_switches.py")
    assert home_rank["down_revision"] == hide_photos["revision"]
    # 쇼츠·게시물 글을 채우고 고친다(2026-11-02).
    captions = _migration("166_shorts_post_captions.py")
    assert captions["down_revision"] == home_rank["revision"]
    # 정산 재시도 상한 칸(2026-11-02).
    failure_cap = _migration("167_finalization_failure_cap.py")
    assert failure_cap["down_revision"] == captions["revision"]
    # 화면 문구표(2026-11-02).
    ui_copy = _migration("168_ui_copy.py")
    assert ui_copy["down_revision"] == failure_cap["revision"]
    # 새 홈·인기 순위 스위치를 켠다(2026-11-03).
    home_on = _migration("169_home_switch_on.py")
    assert home_on["down_revision"] == ui_copy["revision"]
    # 새 쇼츠 화면 스위치를 켠다(2026-11-03).
    shorts_on = _migration("170_shorts_v2_switch_on.py")
    assert shorts_on["down_revision"] == home_on["revision"]
    # 홈 배너 첫 장(2026-11-03).
    banner = _migration("171_first_home_banner.py")
    assert banner["down_revision"] == shorts_on["revision"]
    # 쇼츠 안 본 편 먼저를 켠다(2026-11-03).
    unseen_on = _migration("172_shorts_unseen_first_on.py")
    assert unseen_on["down_revision"] == banner["revision"]
    # 홈 배너 둘째 장(2026-11-03).
    banner_two = _migration("173_second_home_banner.py")
    assert banner_two["down_revision"] == unseen_on["revision"]
    # 숏츠 바로 재생 스위치(2026-11-03).
    play_first = _migration("174_shorts_play_first_switch.py")
    assert play_first["down_revision"] == banner_two["revision"]
    # 숏츠 바로 재생을 켠다(2026-11-03).
    play_first_on = _migration("175_shorts_play_first_on.py")
    assert play_first_on["down_revision"] == play_first["revision"]
    # 계정 언어 zh-HK·콘텐츠 언어 yue(홍콩 광둥어)가 더해진다(2026-11-03).
    cantonese = _migration("176_locale_zh_hk.py")
    assert cantonese["down_revision"] == play_first_on["revision"]
    # 실제 배포 전에 새 화면 스위치를 끈다(2026-11-04).
    switches_off = _migration("177_redesign_switches_off.py")
    assert switches_off["down_revision"] == cantonese["revision"]
    allowance = _migration("178_subscription_call_allowance.py")
    assert allowance["down_revision"] == switches_off["revision"]
    subscriptions = _migration("179_google_subscriptions.py")
    assert subscriptions["down_revision"] == allowance["revision"]
    # 구독 화면 문구를 6개 언어로 ui.copy 에 싣는다(2026-11-04).
    subscription_copy = _migration("180_subscription_ui_copy.py")
    assert subscription_copy["down_revision"] == subscriptions["revision"]
    # 빌링키 등록·결제를 여는 나라 정책(2026-10-28 결정)이 head 를 이어 받는다.
    billing_countries = _migration("181_billing_allowed_countries.py")
    assert billing_countries["down_revision"] == subscription_copy["revision"]
    # 외부 콜백의 「처리 못 한 알림」 표·포트원 처리 끝 시각(ADR-0035 X10)이 head 를 이어 받는다.
    unprocessed = _migration("182_unprocessed_callback.py")
    assert unprocessed["down_revision"] == billing_countries["revision"]
    # 오퍼월(무료 충전소) 포스트백 지급 표·꺼진 공급자 설정(2026-11-06)이 head 를 이어 받는다.
    offerwall = _migration("183_offerwall_reward.py")
    assert offerwall["down_revision"] == unprocessed["revision"]
    # TNK 무료 충전소를 테스터 계정에만 켜는 데이터 리비전이 head 를 이어 받는다.
    tnk_testers = _migration("184_offerwall_tnk_testers.py")
    assert tnk_testers["down_revision"] == offerwall["revision"]
    # 앱 화면 문구 전체에 광둥어를 싣는 데이터 리비전이 head 를 이어 받는다.
    ui_copy_yue = _migration("185_ui_copy_yue.py")
    assert ui_copy_yue["down_revision"] == tnk_testers["revision"]
    # 관계 호칭(남자친구·연인) 문구를 6개 언어로 싣는 데이터 리비전이 head 를 이어 받는다.
    partner_copy = _migration("186_partner_ui_copy.py")
    assert partner_copy["down_revision"] == ui_copy_yue["revision"]
    # TNK 콘솔 리워드 테스트를 통과시키는 데이터 리비전이 head 를 이어 받는다.
    tnk_test_user = _migration("187_offerwall_tnk_test_user.py")
    assert tnk_test_user["down_revision"] == partner_copy["revision"]
    # 177 로 끈 새 홈·순위·새 쇼츠·바로 재생 스위치를 다시 켜는 데이터 리비전이 head 를 이어 받는다.
    switches_on = _migration("188_redesign_switches_on.py")
    assert switches_on["down_revision"] == tnk_test_user["revision"]
    # 앱에 박혀 있던 언어 목록·호감도 규칙을 서버 설정으로 옮긴다(2026-11-03 작성, 189 로 번호를 옮겨 머지).
    server_driven = _migration("189_app_locales_affinity_copy.py")
    assert server_driven["down_revision"] == switches_on["revision"]
    # 홈 배너 나라 칸과 나라별 월 구독 배너가 head 를 이어 받는다.
    subscription_banner = _migration("190_subscription_banner.py")
    assert subscription_banner["down_revision"] == server_driven["revision"]
    # 홈 칩 이름에 광둥어를 넣는 데이터 리비전이 head 를 이어 받는다.
    category_yue = _migration("191_category_labels_yue.py")
    assert category_yue["down_revision"] == subscription_banner["revision"]
    # 앱 문구 중 광둥어가 빠진 12개를 채우는 데이터 리비전이 head 를 이어 받는다.
    ui_copy_gaps = _migration("192_ui_copy_yue_gaps.py")
    assert ui_copy_gaps["down_revision"] == category_yue["revision"]
    # 회원 무리별 콘텐츠 노출 설정 행(`content.segments`)이 head 를 이어 받는다.
    content_segments = _migration("193_content_segments.py")
    assert content_segments["down_revision"] == ui_copy_gaps["revision"]
    # 정다온·윤서린·남규리의 한국어 목소리를 ko-F-12·13·14 로 바꾸는 데이터 리비전이 head 를 이어 받는다.
    ko_voices = _migration("194_character_ko_voices_f12_f14.py")
    assert ko_voices["down_revision"] == content_segments["revision"]
    legacy_access = _migration("195_legacy_ui_content_access.py")
    assert legacy_access["down_revision"] == ko_voices["revision"]
    android_access = _migration("196_android_only_content_access.py")
    assert android_access["down_revision"] == legacy_access["revision"]
    ack_ended = _migration("197_run_event_ack_ended.py")
    assert ack_ended["down_revision"] == android_access["revision"]
    assert _heads() == [ack_ended["revision"]]
    assert not (VERSIONS / "043_resumable_video_call.py").exists()


def test_history_reference_migration_refuses_lossy_downgrade():
    migration = _migration("061_chat_history_references.py")

    class Result:
        def scalar(self):
            return 1

    class Bind:
        def execute(self, statement):
            assert "chat_stream_turn_id IS NOT NULL" in str(statement)
            assert "user_message_fingerprint IS NOT NULL" in str(statement)
            return Result()

    class Operations:
        def get_bind(self):
            return Bind()

        def drop_constraint(self, *args, **kwargs):  # pragma: no cover
            raise AssertionError("destructive downgrade must not begin")

        def drop_column(self, *args, **kwargs):  # pragma: no cover
            raise AssertionError("destructive downgrade must not begin")

    migration["downgrade"].__globals__["op"] = Operations()
    with pytest.raises(RuntimeError, match="restore dialogue bodies first"):
        migration["downgrade"]()


def test_legal_consent_migrations_do_not_drop_records_on_downgrade():
    for filename in (
        "047_member_consent.py",
        "048_terms_document.py",
        "049_terms_document_retirement.py",
        "050_payment_legal_retention.py",
        "090_action_consent.py",
    ):
        tree = ast.parse((VERSIONS / filename).read_text(encoding="utf-8"))
        downgrade = next(
            node
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == "downgrade"
        )
        assert len(downgrade.body) == 1
        assert isinstance(downgrade.body[0], ast.Pass)
