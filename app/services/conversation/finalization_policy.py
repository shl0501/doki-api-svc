"""Normal progress polling and consecutive dependency failure backoff."""

from app.services.common import worker_timing as timing

#: 정산 재시도 상한(`finalization_failure_cap_enabled`)이 세는 재시도 코드. chat-svc 가 응답했는데도
#: 정산할 수 없었던 경우만 넣는다. 전송 실패(RUN_UNAVAILABLE·ATTEMPT_FAILED·ATTEMPT_TIMEOUT·
#: CLOSE_UNAVAILABLE 등)는 chat-svc 장애에서도 이어지므로 넣지 않는다 — 넣으면 장애 한 시간 만에
#: 진행 중인 실행까지 정산 없이 닫힌다. 그 코드들은 failure_count 와 백오프만 올린다.
CAP_COUNTED_CODES = frozenset({"SETTLEMENT_UNAVAILABLE"})


def retry_delay_seconds(*, error_code: str, failure_count: int) -> float:
    if error_code == "GENERATION_PENDING":
        return timing.FINALIZATION_PENDING_POLL_SECONDS
    exponent = min(max(failure_count - 1, 0), timing.FINALIZATION_BACKOFF_EXPONENT_CAP)
    return min(timing.FINALIZATION_BACKOFF_MAX_SECONDS, 2**exponent)
