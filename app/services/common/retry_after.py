"""클라이언트에 주는 재시도 힌트.

용량이 찼거나 앞선 요청이 아직 처리 중일 때 곧 다시 오라고 알린다. 자리마다 다른 값을
줄 이유가 없어 하나로 둔다.
"""

RETRY_AFTER_SECONDS = "1"
RETRY_AFTER_HEADERS = {"Retry-After": RETRY_AFTER_SECONDS}
