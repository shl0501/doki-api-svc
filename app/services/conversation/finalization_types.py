from dataclasses import asdict, dataclass
from enum import StrEnum
from uuid import UUID


@dataclass(frozen=True, slots=True)
class RunIdentity:
    run_id: str
    member_id: int
    character_id: int
    stage_uid: UUID
    affinity_base: dict[str, int] | None


@dataclass(frozen=True, slots=True)
class StoredSettlement:
    run_id: str
    stage_uid: UUID
    passed: bool
    axes: dict[str, int] | None
    reason_codes: tuple[str, ...]
    final_dialogue: str | None
    applied_stage: int

    def to_json(self) -> dict:
        value = asdict(self)
        value["stage_uid"] = str(self.stage_uid)
        value["reason_codes"] = list(self.reason_codes)
        return value

    @classmethod
    def from_json(cls, value: dict) -> "StoredSettlement":
        return cls(
            **{
                **value,
                "stage_uid": UUID(value["stage_uid"]),
                "reason_codes": tuple(value["reason_codes"]),
            }
        )


@dataclass(frozen=True, slots=True)
class FinalizationClaim:
    identity: RunIdentity
    lease_token: UUID
    claimed_version: int
    force_finalize: bool
    requested_turn_no: int | None
    attempt_count: int
    close_without_settlement: bool = False
    failure_count: int = 0
    lifecycle_operation_id: str | None = None


class AttemptOutcome(StrEnum):
    SUCCEEDED = "succeeded"
    NOT_EXHAUSTED = "not_exhausted"
    RETRY = "retry"
    DEFERRED = "deferred"
    LEASE_LOST = "lease_lost"


@dataclass(frozen=True, slots=True)
class CallEndState:
    call_id: int
    run_id: str | None
    completed: bool
    settlement: StoredSettlement | None
