"""Normal progress polling and consecutive dependency failure backoff."""

from app.services.common import worker_timing as timing


def retry_delay_seconds(*, error_code: str, failure_count: int) -> float:
    if error_code == "GENERATION_PENDING":
        return timing.FINALIZATION_PENDING_POLL_SECONDS
    exponent = min(max(failure_count - 1, 0), timing.FINALIZATION_BACKOFF_EXPONENT_CAP)
    return min(timing.FINALIZATION_BACKOFF_MAX_SECONDS, 2**exponent)
