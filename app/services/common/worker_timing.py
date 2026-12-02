"""배경 루프(정산·완료 적용·이벤트 영수증·생성 복구)가 쓰는 시간과 배치 값.

여기 값은 **설정이 아니다.** 서로 부등식으로 묶여 있어서 하나만 바꾸면 lease 가 실행
시간보다 짧아지고, 그러면 아직 일하고 있는 작업을 다른 프로세스가 다시 잡는다. 바꿀 때는
`tests/test_worker_timing.py` 가 고정한 관계를 함께 본다.

lease 자체는 상수가 아니라 계산값이다. 환경 설정(DB·REST 타임아웃)과 아래 값으로
각 모듈이 계산한다.
"""

# ── 한 번의 루프 패스 ─────────────────────────────────────────────
#: 소비·ACK·복구·완료 적용의 패스 하나가 쓸 수 있는 시간. 복구 lease 가 이 값을 품는다.
LOOP_PASS_TIMEOUT_SECONDS = 60
#: 한 패스가 잡는 건수. chat-svc 가 한 번에 받는 상한(`chat_svc_limits.MAX_BATCH_ITEMS`)을
#: 넘을 수 없고, 진단 집계도 같은 수에서 자른다.
LOOP_BATCH_LIMIT = 20

# ── 완료 적용 ─────────────────────────────────────────────────────
#: 완료 하나를 적용하는 동안 쥐는 lease. 패스 시간과 DB 세션 상한을 합친 것보다 길어야 한다.
COMPLETION_APPLY_LEASE_SECONDS = 120

# ── 이벤트 영수증 ─────────────────────────────────────────────────
#: 미뤄진 영수증·ACK·투영을 다시 볼 때까지의 시간.
RECEIPT_RETRY_SECONDS = 5
#: 오래 묵은 채 미뤄지는 영수증의 재시도 상한. chat-svc release 가 받는 상한(60초)과 같다.
RECEIPT_RETRY_MAX_SECONDS = 60
#: 영수증의 나이(이벤트 확정 뒤 경과)를 이 값으로 나눈 만큼 재시도를 늦춘다 — 몇 초 된 영수증은
#: 기본값 그대로, 몇 분·몇 시간 묵은 것은 상한까지. 끝내 묶이지 않는 영수증(지운 run 등)이
#: 5초마다 claim·release 를 되풀이해 DB 를 갉지 않게 한다(dev 2026-10-26, 369건·초당 약 20 release).
RECEIPT_RETRY_AGE_DIVISOR = 10
#: 미뤄진 영수증을 더 기다리지 않는 나이(이벤트 확정 뒤 경과). 이 나이를 넘기면 격리로 넘기고
#: chat-svc 에 끝났다고 알린다. 묶임이 늦게 생기는 정상 경로 가운데 가장 긴 것이 방치된 통화
#: 정리(`stale_call_idle_minutes`, 30분)이고 그 두 배로 잡았다. 끝이 없으면 묶일 곳이 사라진
#: 영수증(탈퇴로 run 기록이 지워진 것 등)이 60초마다 영원히 돈다(dev 2026-12-02, 316건·초당 약 5 release).
RECEIPT_GIVE_UP_SECONDS = 3600


def receipt_retry_seconds(age_seconds: float) -> int:
    """이벤트가 확정된 지 `age_seconds` 지난 영수증을 다시 볼 때까지의 초."""
    return int(min(RECEIPT_RETRY_MAX_SECONDS,
                   max(RECEIPT_RETRY_SECONDS, age_seconds // RECEIPT_RETRY_AGE_DIVISOR)))

# ── 생성 복구(event-driven) ───────────────────────────────────────
#: 턴을 묶은 뒤 첫 복구 점검까지의 시간. 정상 스트림이 끝날 시간을 준다.
TURN_RECOVERY_FIRST_DUE_SECONDS = 30
#: 복구 lease 에 얹는 스케줄링 여유.
RECOVERY_LEASE_MARGIN_SECONDS = 30
#: 연속으로 놓친 횟수의 상한. backoff 의 지수가 여기서 멈춘다.
RECOVERY_MISS_CAP = 6
RECOVERY_BACKOFF_BASE_SECONDS = 5
RECOVERY_BACKOFF_MAX_SECONDS = 60

# ── 스트림 참조 reconcile ─────────────────────────────────────────
RECONCILE_MISS_CAP = 6
RECONCILE_BACKOFF_MAX_SECONDS = 30
#: 결과를 놓치지 않았을 때 다음 점검까지의 시간.
RECONCILE_NORMAL_DELAY_SECONDS = 1

# ── 정산 재시도 ───────────────────────────────────────────────────
#: 대사가 아직 만들어지는 중일 때의 폴링 간격.
FINALIZATION_PENDING_POLL_SECONDS = 1.0
FINALIZATION_BACKOFF_MAX_SECONDS = 60.0
#: backoff 지수의 상한. 2**6 = 64 가 위 최대값을 넘으므로 실제 상한은 최대값이다.
FINALIZATION_BACKOFF_EXPONENT_CAP = 6

# ── 정산 dispatch ────────────────────────────────────────────────
#: run 이 사라졌는지 확인하는 조회 한 번의 몫.
RUN_GONE_CONFIRM_ALLOWANCE_SECONDS = 10.0
DISPATCH_LEASE_FLOOR_SECONDS = 90.0
DISPATCH_LEASE_MARGIN_SECONDS = 30


def recovery_backoff_seconds(misses: int) -> int:
    return min(
        RECOVERY_BACKOFF_MAX_SECONDS,
        RECOVERY_BACKOFF_BASE_SECONDS * 2 ** (misses - 1),
    )


def reconcile_backoff_seconds(misses: int) -> int:
    return min(RECONCILE_BACKOFF_MAX_SECONDS, 2 ** (misses - 1))
