"""배경 루프의 시간 값이 지켜야 하는 관계.

이 값들은 서로 묶여 있다. lease 가 실행 시간보다 짧으면 아직 일하고 있는 작업을 다른
프로세스가 다시 잡는다. 값 하나를 바꿀 때 나머지가 함께 맞는지 여기서 본다.

값 자체도 고정한다. 흩어져 있던 숫자를 한 모듈로 모으면서 동작을 바꾸지 않았다는 것을
남겨 두기 위해서다.
"""

import pytest

from app.config import Settings
from app.services.character import chat_svc_batch, chat_svc_limits
from app.services.chat_stream import reconcile_schedule, retrieval
from app.services.common import worker_timing as timing
from app.services.conversation import (
    event_driven_recovery,
    finalization_policy,
    finalization_worker,
)


@pytest.fixture
def settings(monkeypatch):
    value = Settings(_env_file=None, debug=True)
    monkeypatch.setattr("app.config.get_settings", lambda: value)
    monkeypatch.setattr(reconcile_schedule, "get_settings", lambda: value)
    return value


def test_values_are_the_ones_that_were_scattered_in_the_code():
    assert timing.LOOP_PASS_TIMEOUT_SECONDS == 60
    assert timing.LOOP_BATCH_LIMIT == 20
    assert timing.COMPLETION_APPLY_LEASE_SECONDS == 120
    assert timing.RECEIPT_RETRY_SECONDS == 5
    assert timing.TURN_RECOVERY_FIRST_DUE_SECONDS == 30
    assert timing.RECOVERY_LEASE_MARGIN_SECONDS == 30
    assert timing.RUN_GONE_CONFIRM_ALLOWANCE_SECONDS == 10.0
    assert timing.DISPATCH_LEASE_FLOOR_SECONDS == 90.0
    assert timing.DISPATCH_LEASE_MARGIN_SECONDS == 30
    assert reconcile_schedule.MAX_RECONCILE_TURNS == 32
    assert reconcile_schedule.SWEEP_SCHEDULING_MARGIN_SECONDS == 10.0
    assert chat_svc_limits.MAX_BATCH_ITEMS == 20
    assert chat_svc_limits.MAX_ITEM_BYTES == 16 * 1024
    assert chat_svc_limits.MAX_RESPONSE_BYTES == 384 * 1024


@pytest.mark.parametrize(
    ("misses", "seconds"), [(1, 5), (2, 10), (3, 20), (4, 40), (5, 60), (6, 60)]
)
def test_recovery_backoff_schedule(misses, seconds):
    assert timing.recovery_backoff_seconds(misses) == seconds


@pytest.mark.parametrize(
    ("misses", "seconds"), [(1, 1), (2, 2), (3, 4), (4, 8), (5, 16), (6, 30)]
)
def test_reconcile_backoff_schedule(misses, seconds):
    assert timing.reconcile_backoff_seconds(misses) == seconds


@pytest.mark.parametrize(
    ("failures", "seconds"),
    [(0, 1), (1, 1), (2, 2), (3, 4), (6, 32), (7, 60.0), (50, 60.0)],
)
def test_finalization_backoff_schedule(failures, seconds):
    assert (
        finalization_policy.retry_delay_seconds(error_code="X", failure_count=failures)
        == seconds
    )


def test_pending_generation_is_polled_not_backed_off():
    assert (
        finalization_policy.retry_delay_seconds(
            error_code="GENERATION_PENDING", failure_count=9
        )
        == 1.0
    )


def test_a_deferred_receipt_waits_longer_than_any_late_binding(settings):
    """묶임이 늦게 생기는 정상 경로(방치된 통화 정리·유휴 정산 정리)보다 오래 기다린 뒤에만 끝낸다."""
    assert timing.RECEIPT_GIVE_UP_SECONDS == 3600
    assert timing.RECEIPT_GIVE_UP_SECONDS >= 2 * settings.stale_call_idle_minutes * 60
    assert timing.RECEIPT_GIVE_UP_SECONDS > settings.finalization_idle_sweep_age_seconds
    # 끝내기 직전의 영수증은 재시도 상한 간격으로 돌고 있다.
    assert timing.receipt_retry_seconds(timing.RECEIPT_GIVE_UP_SECONDS) == timing.RECEIPT_RETRY_MAX_SECONDS


def test_a_loop_pass_never_claims_more_than_chat_svc_accepts():
    assert timing.LOOP_BATCH_LIMIT <= chat_svc_limits.MAX_BATCH_ITEMS
    assert chat_svc_batch.MAX_BATCH_REFERENCES <= chat_svc_limits.MAX_BATCH_ITEMS


def test_history_lookup_fan_out_fits_its_lane(settings):
    assert retrieval.MAX_LOOKUP_CONCURRENCY <= settings.chat_history_lookup_concurrency


def test_completion_lease_outlives_one_apply(settings):
    """적용 한 번의 상한과 DB 세션 상한을 합친 것보다 lease 가 길어야 한다."""
    assert timing.COMPLETION_APPLY_LEASE_SECONDS > (
        timing.LOOP_PASS_TIMEOUT_SECONDS + settings.call_finalization_db_timeout_seconds
    )


def test_recovery_lease_outlives_one_pass(settings, monkeypatch):
    monkeypatch.setattr("app.config.get_settings", lambda: settings)

    lease = event_driven_recovery.lease_seconds()

    assert lease > timing.LOOP_PASS_TIMEOUT_SECONDS
    assert lease == (
        60
        + 2 * settings.call_finalization_db_timeout_seconds
        + 2 * settings.db_cleanup_timeout_seconds
        + 30
    )


def test_reconcile_lease_outlives_its_sweep(settings):
    assert reconcile_schedule.lease_seconds() > reconcile_schedule.execution_seconds()


def test_dispatch_lease_outlives_its_attempt(settings):
    attempt = finalization_worker.attempt_timeout_seconds(settings)
    lease = finalization_worker.lease_timeout_seconds(settings)

    assert lease > attempt
    assert lease >= timing.DISPATCH_LEASE_FLOOR_SECONDS


def test_first_recovery_check_waits_for_a_normal_stream_to_finish():
    """정상 스트림이 끝나기 전에 복구가 끼어들면 같은 턴을 두 번 다룬다."""
    assert timing.TURN_RECOVERY_FIRST_DUE_SECONDS > timing.RECEIPT_RETRY_SECONDS


def test_receipt_retry_grows_with_age_between_the_base_and_the_release_cap():
    assert timing.receipt_retry_seconds(0) == timing.RECEIPT_RETRY_SECONDS
    assert timing.receipt_retry_seconds(30) == timing.RECEIPT_RETRY_SECONDS
    assert timing.receipt_retry_seconds(300) == 30
    assert timing.receipt_retry_seconds(10_800) == timing.RECEIPT_RETRY_MAX_SECONDS
    assert timing.receipt_retry_seconds(-5) == timing.RECEIPT_RETRY_SECONDS  # 시계 어긋남
    # chat-svc release 가 받는 상한(1..60)을 넘지 않는다.
    assert timing.RECEIPT_RETRY_MAX_SECONDS == 60
