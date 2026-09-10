"""Run the retry races with independent PostgreSQL transactions and real locks."""

import pytest

from tests import test_chat_stream_retry_race as exercises
from tests.finalization_helpers import stub_run_identity
from tests.integration.test_call_finalization_postgres import pg_factory as pg_factory


@pytest.mark.parametrize(
    "exercise",
    [
        exercises.test_duplicate_retry_commands_and_delayed_receipt_keep_target_two,
        exercises.test_preflight_cannot_spend_concurrent_new_failure_as_another_retry,
        exercises.test_closed_retry_retirement_cannot_erase_newer_accepted_claim_winner,
    ],
    ids=["duplicate-target", "request-ceiling", "stale-closure-claim"],
)
async def test_target_attempt_race_on_postgres(pg_factory, monkeypatch, exercise):
    stub_run_identity(monkeypatch)
    await exercise(monkeypatch, pg_factory)


@pytest.mark.parametrize(
    "confirmed_closed,barrier",
    [(False, False), (False, True), (True, False), (True, True)],
)
async def test_retry_retirement_requires_both_closure_proofs(
    pg_factory, monkeypatch, confirmed_closed, barrier
):
    stub_run_identity(monkeypatch)
    await exercises.test_only_confirmed_closed_run_can_retire_exact_pending_retry(
        monkeypatch, pg_factory, confirmed_closed, barrier
    )
