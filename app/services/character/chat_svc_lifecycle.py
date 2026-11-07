"""Bounded, authenticated operational command/result transport; no dialogue payloads."""

from __future__ import annotations

from app.services.character.chat_svc_http import ChatSvcClients
import asyncio
import hashlib
import json
from typing import Annotated, Literal, NamedTuple
from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.errors import UpstreamFailure
from app.services.character import chat_svc_limits as limits
from app.errors import ReasonedError
from app.services.character import chat_svc
from app.services.observability.request_context import (
    REQUEST_ID_HEADER,
    outbound_request_id,
)
from app.services.common.capacity import (
    CapacityExceeded,
    capacity_scope,
    current_capacity_purpose,
    get_budgets,
)

Token = Annotated[str, StringConstraints(min_length=1, max_length=128)]
Count = Annotated[int, Field(strict=True, ge=0, le=2**31 - 1)]
Kind = Literal["FINALIZE", "CLOSE_WITHOUT_SETTLEMENT"]
MAX_RESPONSE_BYTES = limits.MAX_RESPONSE_BYTES


class LifecycleTransportError(ReasonedError, UpstreamFailure):
    """chat-svc run 수명 주기(상태·명령·완료) 호출이 실패했다. 호출자가 잡아 다시 하거나 미룬다."""

    code = "CHAT_LIFECYCLE_TRANSPORT_FAILED"


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SettlementResult(StrictBody):
    outcome: Literal["PASS", "FAIL"]
    reasonCodes: list[Annotated[str, StringConstraints(max_length=256)]] = Field(
        max_length=32
    )
    # `/finalize` 응답의 `settlement.affinityScore`·`affinityTarget` 과 같은 저장값이다.
    # 공략도로 판정하지 않은 계약이면 None. 음수는 원장에 쓸 수 없어 거절한다
    # (`chat_svc._rejected_affinity` 와 같은 기준). 키는 필수다 — digest 는 chat-svc 가 보낸
    # 모양 그대로 다시 계산하므로 기본값을 두면 빠진 키가 null 로 채워져 digest 가 어긋난다.
    affinityScore: Annotated[int, Field(strict=True, ge=0)] | None
    affinityTarget: Annotated[int, Field(strict=True, ge=0)] | None


class LifecycleResult(StrictBody):
    kind: Literal["SETTLED", "CLOSED"]
    status: Literal["COMPLETED", "ABANDONED"]
    turnLimit: Annotated[int, Field(strict=True, ge=1, le=2**31 - 1)] | None
    cutoffTurn: Count
    assessedThroughTurn: Count
    settlement: SettlementResult | None
    axes: (
        dict[
            Annotated[str, StringConstraints(min_length=1, max_length=64)],
            Annotated[int, Field(strict=True, ge=-(2**31), le=2**31 - 1)],
        ]
        | None
    )

    @model_validator(mode="after")
    def coherent(self):
        if self.axes is not None and len(self.axes) > 16:
            raise ValueError("too many axes")
        if self.kind == "SETTLED":
            if (
                self.status != "COMPLETED"
                or self.turnLimit is None
                or self.settlement is None
            ):
                raise ValueError("invalid settled closure")
            if (
                self.assessedThroughTurn != self.cutoffTurn
                or self.cutoffTurn > self.turnLimit
            ):
                raise ValueError("unassessed settlement")
        elif self.settlement is not None or not (
            self.status == "ABANDONED"
            and self.turnLimit is not None
            or self.status == "COMPLETED"
            and self.turnLimit is None
        ):
            raise ValueError("invalid unjudged closure")
        return self


class Completion(StrictBody):
    operationId: Token
    claimToken: UUID
    resultVersion: Literal[1]
    resultDigest: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    userId: Token
    runId: Token
    characterUid: UUID
    chapterUid: UUID
    commandKind: Kind
    result: LifecycleResult
    runState: dict | None = None

    @model_validator(mode="before")
    @classmethod
    def strict_version(cls, value):
        if isinstance(value, dict) and type(value.get("resultVersion")) is not int:
            raise ValueError("result version must be an integer")
        return value

    @model_validator(mode="after")
    def verify_result(self):
        raw = json.dumps(
            self.result.model_dump(mode="json"),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        if len(raw) > limits.MAX_ITEM_BYTES or hashlib.sha256(raw).hexdigest() != self.resultDigest:
            raise ValueError("invalid lifecycle result digest or size")
        if self.runState is not None:
            from app.services.character.chat_svc_events import RunEventV1
            state = RunEventV1.parse(self.runState).to_wire()
            if (state['eventKind'], state['ownerId'], state['runId'],
                state['characterUid'], state['chapterUid']) != (
                'RUN_STATE', self.userId, self.runId, str(self.characterUid), str(self.chapterUid)
            ) or (state['status'], state['admissionClosed'], state['turnLimit']) != (
                self.result.status, True, self.result.turnLimit
            ):
                raise ValueError('completion terminal state mismatch')
            # Closure can retain a null cutoff, and a later scalar snapshot can
            # include a proposal turn or assessment beyond the frozen result.
            # Readiness still requires the entire state's contiguous used cursor.
            if (state['cutoffTurn'] != self.result.cutoffTurn
                and not (self.result.kind == 'CLOSED' and state['cutoffTurn'] is None)
                or state['usedTurns'] < self.result.cutoffTurn
                or not self.result.assessedThroughTurn <= state['assessedThroughTurn'] <= state['usedTurns']):
                raise ValueError('completion terminal cursor mismatch')
        return self

    def acknowledgement(self):
        return {
            "operationId": self.operationId,
            "claimToken": str(self.claimToken),
            "resultVersion": self.resultVersion,
            "resultDigest": self.resultDigest,
        }


class CompletionReference(StrictBody):
    operationId: Token
    claimToken: UUID
    resultVersion: Literal[1]
    resultDigest: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]

    @model_validator(mode="before")
    @classmethod
    def strict_version(cls, value):
        if isinstance(value, dict) and type(value.get("resultVersion")) is not int:
            raise ValueError("result version must be an integer")
        return value


class LifecycleStatus(StrictBody):
    runId: Token
    characterUid: UUID
    chapterUid: UUID
    status: Literal["ACTIVE", "RESOLVING", "COMPLETED", "ABANDONED"]
    turnLimit: Annotated[int, Field(strict=True, ge=1, le=2**31 - 1)] | None
    usedTurns: Count
    remainingTurns: Count | None

    @model_validator(mode="after")
    def coherent(self):
        expected = (
            None if self.turnLimit is None else max(0, self.turnLimit - self.usedTurns)
        )
        if self.remainingTurns != expected:
            raise ValueError("invalid lifecycle turn budget")
        return self


async def _request(
    chat: ChatSvcClients,
    path,
    body=None,
    *,
    member_id=None,
    expected_status=200,
    method="POST",
    max_bytes=MAX_RESPONSE_BYTES,
    with_status=False,
):
    rest = chat.lookup
    if not rest.configured:
        raise LifecycleTransportError("not configured")
    settings = rest.settings
    headers = {"X-RQC-Internal-Token": settings.chat_svc_internal_token}
    # 정산·종료 명령도 같은 상관관계 ID 를 싣는다. 예전에는 이 경로만 헤더가 없어
    # chat-svc 가 매번 새 ID 를 만들었다. 켜져 있을 때만 — 요청 밖이면 job-<uuid> 다.
    if settings.chat_svc_job_request_id_enabled:
        headers[REQUEST_ID_HEADER] = outbound_request_id(job_fallback=True)
    if member_id is not None:
        headers["X-User-Id"] = str(member_id)
    url = settings.chat_svc_base_url.rstrip("/") + path

    async def receive(client):
        # 시한은 클라이언트(chat.lookup)에 실려 있다.
        async with client.stream(method, url, headers=headers, json=body) as response:
            accepted = (
                expected_status if isinstance(expected_status, tuple) else (expected_status,)
            )
            if response.status_code not in accepted:
                raise LifecycleTransportError("unexpected lifecycle response")
            raw = bytearray()
            async for chunk in response.aiter_bytes():
                if len(raw) + len(chunk) > max_bytes:
                    raise LifecycleTransportError("lifecycle response too large")
                raw.extend(chunk)
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise LifecycleTransportError("invalid lifecycle body")
        return (value, response.status_code) if with_status else value

    try:
        with capacity_scope(
            "finalization", purpose=current_capacity_purpose() or "end"
        ):
            async with asyncio.timeout(rest.deadline()):
                async with get_budgets().permit():
                    return await receive(rest.client)
    except (httpx.HTTPError, CapacityExceeded, TimeoutError, ValueError) as exc:
        raise LifecycleTransportError("lifecycle transport unavailable") from exc


async def read_status(chat: ChatSvcClients, member_id, run_id):
    body = await _request(
        chat,
        chat_svc.ChatSvcRest.run_path(run_id, "lifecycle-status"),
        member_id=member_id,
        method="GET",
        max_bytes=limits.MAX_ITEM_BYTES,
    )
    try:
        result = LifecycleStatus.model_validate(body)
    except ValueError as exc:
        raise LifecycleTransportError("invalid lifecycle status") from exc
    if result.runId != run_id:
        raise LifecycleTransportError("lifecycle status identity mismatch")
    return result


class CommandAcceptance(NamedTuple):
    """What Chat answered to one command POST.

    202 is the barrier alone: the command is durable and a consumer will finish
    it. 200 means Chat finished it inside admission and `completion` carries
    the same leased result its claim endpoint would have returned, so the
    caller can apply it through the receive path at once instead of polling.
    """

    state: str
    completion: Completion | None = None


async def send_command(chat: ChatSvcClients, member_id, run_id, body):
    response, status = await _request(
        chat,
        chat_svc.ChatSvcRest.run_path(run_id, "lifecycle"),
        body,
        member_id=member_id,
        expected_status=(200, 202),
        with_status=True,
    )
    keys = {"operationId", "runId", "commandKind", "state"}
    if status == 200:
        keys = keys | {"completion"}
    if (
        set(response) != keys
        or (
            response.get("operationId"),
            response.get("runId"),
            response.get("commandKind"),
        )
        != (body["operationId"], run_id, body["commandKind"])
        or response.get("state")
        not in {"PENDING", "WAITING_ASSESSMENT", "SUCCEEDED", "FAILED"}
    ):
        raise LifecycleTransportError("command acceptance identity mismatch")
    if status != 200:
        return CommandAcceptance(response["state"])
    if response["state"] != "SUCCEEDED":
        raise LifecycleTransportError("settled acceptance without a succeeded state")
    try:
        completion = Completion.model_validate(response["completion"])
    except ValueError as exc:
        raise LifecycleTransportError("invalid settled completion") from exc
    if (completion.operationId, completion.runId, completion.commandKind) != (
        body["operationId"], run_id, body["commandKind"]
    ):
        raise LifecycleTransportError("settled completion identity mismatch")
    return CommandAcceptance("SUCCEEDED", completion)


async def claim_completions(chat: ChatSvcClients, *, limit=limits.MAX_BATCH_ITEMS):
    body = await _request(chat, "/internal/lifecycle-completions:claim", {"limit": limit})
    values = body.get("completions")
    if (
        set(body) != {"completions"}
        or not isinstance(values, list)
        or len(values) > limit
    ):
        raise LifecycleTransportError("invalid completion batch")
    try:
        events = tuple(Completion.model_validate(value) for value in values)
    except ValueError as exc:
        raise LifecycleTransportError("invalid completion") from exc
    if len({event.operationId for event in events}) != len(events):
        raise LifecycleTransportError("duplicate completion")
    return events


async def acknowledge(chat: ChatSvcClients, events):
    if not events:
        return ()
    return await acknowledge_references(chat, tuple(e.acknowledgement() for e in events))


async def acknowledge_references(chat: ChatSvcClients, references):
    if not references:
        return ()
    body = await _request(
        chat,
        "/internal/lifecycle-completions:ack", {"acks": list(references)}
    )
    acknowledged = body.get("acked")
    expected = {reference["operationId"] for reference in references}
    if (
        set(body) != {"acked"}
        or not isinstance(acknowledged, list)
        or any(
            not isinstance(value, str) or value not in expected
            for value in acknowledged
        )
        or len(set(acknowledged)) != len(acknowledged)
    ):
        raise LifecycleTransportError("invalid acknowledgement")
    return tuple(acknowledged)


async def release_references(chat: ChatSvcClients, references):
    if not references:
        return ()
    if len(references) > limits.MAX_BATCH_ITEMS:
        raise LifecycleTransportError("too many completion releases")
    try:
        releases = [
            CompletionReference.model_validate(reference).model_dump(mode="json")
            for reference in references
        ]
    except ValueError as exc:
        raise LifecycleTransportError("invalid completion release") from exc
    body = await _request(
        chat,
        "/internal/lifecycle-completions:release",
        {"releases": releases},
        max_bytes=limits.MAX_ITEM_BYTES,
    )
    released = body.get("released")
    expected = {reference["operationId"] for reference in releases}
    if (
        set(body) != {"released"}
        or not isinstance(released, list)
        or any(not isinstance(value, str) or value not in expected for value in released)
        or len(set(released)) != len(released)
    ):
        raise LifecycleTransportError("invalid completion release")
    return tuple(released)
