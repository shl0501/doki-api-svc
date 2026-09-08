"""Normal progress polling and consecutive dependency failure backoff."""


def retry_delay_seconds(*, error_code: str, failure_count: int) -> float:
    if error_code == "GENERATION_PENDING":
        return 1.0
    return min(60.0, 2 ** min(max(failure_count - 1, 0), 6))
