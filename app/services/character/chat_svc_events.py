# Wire validation mirrors Chat C6 domain/run_event.py; no runtime cross-repo dependency.
"""Immutable, bounded wire facts; never contain dialogue or request bodies."""
from __future__ import annotations

from app.services.character.chat_svc_http import ChatSvcClients
from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib
import json

from app.errors import UpstreamFailure
from app.services.character import chat_svc_limits as limits
from app.errors import ReasonedError

MAX_EVENT_BYTES = limits.MAX_ITEM_BYTES
COMMON = {'eventId','eventKind','schemaVersion','ownerId','runId','characterUid','chapterUid','stateVersion','committedAt'}
GENERATION = {'jobId','attempt','turnNo','terminalEventId','outcome','canonicalResultRef','segmentCount'}
FAILURE = {'errorCode','retryable','committedTurnNo'}
ASSESSMENT = {'jobId','attempt','turnNo','affinity'}
STATE = {'admissionClosed','status','turnLimit','usedTurns','assessedThroughTurn','cutoffTurn','contentRef'}
KIND_FIELDS = {'GENERATION_TERMINAL': GENERATION, 'RUN_STATE': STATE, 'ASSESSMENT_READY': ASSESSMENT}


def canonical_json(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _integer(value, name):
    if type(value) is not int or not 0 <= value <= 9_223_372_036_854_775_807:
        raise ValueError(f'{name} must be a nonnegative integer')


def _identifier(value, name):
    if not isinstance(value, str) or not 1 <= len(value) <= 128:
        raise ValueError(f'{name} must be a bounded identifier')


@dataclass(frozen=True, slots=True)
class RunEventV1:
    _wire_json: str

    @classmethod
    def parse(cls, payload: dict) -> RunEventV1:
        data = json.loads(canonical_json(payload))
        supplied_digest = data.pop('digest', None)
        if not isinstance(supplied_digest, str) or len(supplied_digest) != 64:
            raise ValueError('run event digest is required')
        kind = data.get('eventKind')
        if kind not in KIND_FIELDS:
            raise ValueError('unknown or missing run event fields')
        if kind == 'GENERATION_TERMINAL' and data.get('outcome') == 'FAILED':
            required = COMMON | GENERATION | FAILURE
        else:
            required = COMMON | KIND_FIELDS[kind]
        if set(data) != required:
            raise ValueError('unknown or missing run event fields')
        if type(data['schemaVersion']) is not int or data['schemaVersion'] != 1:
            raise ValueError('unsupported schema version')
        for name in ('eventId','ownerId','runId','characterUid','chapterUid'):
            _identifier(data[name], name)
        _integer(data['stateVersion'], 'stateVersion')
        try:
            instant = datetime.fromisoformat(data['committedAt'].replace('Z', '+00:00'))
            if instant.utcoffset() != timedelta(0):
                raise ValueError('timestamp must be UTC')
        except (TypeError, AttributeError) as error:
            raise ValueError('invalid committedAt') from error
        if kind == 'GENERATION_TERMINAL':
            for name in ('attempt','turnNo','segmentCount'):
                _integer(data[name], name)
            for name in ('jobId','terminalEventId'):
                _identifier(data[name], name)
            if data['outcome'] not in {'READY','FAILED'}:
                raise ValueError('invalid generation outcome')
            reference = data['canonicalResultRef']
            committed = data.get('committedTurnNo')
            if data['outcome'] == 'FAILED':
                _identifier(data['errorCode'], 'errorCode')
                if type(data['retryable']) is not bool:
                    raise ValueError('retryable must be boolean')
                if committed is not None:
                    _integer(committed, 'committedTurnNo')
            has_result = data['outcome'] == 'READY' or committed is not None
            expected = {k: data[k] for k in ('ownerId','runId','jobId','attempt','terminalEventId')}
            if reference != (expected if has_result else None):
                raise ValueError('canonical reference does not match event identity')
        elif kind == 'ASSESSMENT_READY':
            _identifier(data['jobId'], 'jobId')
            for name in ('attempt','turnNo'):
                _integer(data[name], name)
            affinity = data['affinity']
            if not isinstance(affinity, dict) or set(affinity) != {
                'score','target','rulesVersion','categoryTotals','lastTurn',
            }:
                raise ValueError('unknown or missing affinity fields')
            _integer(affinity['target'], 'target')
            _identifier(affinity['rulesVersion'], 'rulesVersion')
            if not isinstance(affinity['categoryTotals'], dict):
                raise ValueError('categoryTotals must be an object')
            for category, total in affinity['categoryTotals'].items():
                _identifier(category, 'category')
                _integer(total, 'category total')
            last = affinity['lastTurn']
            if last is not None:
                if not isinstance(last, dict):
                    raise ValueError('lastTurn must be an object or null')
                _integer(last.get('turnNo'), 'lastTurn.turnNo')
                if last['turnNo'] != data['turnNo']:
                    raise ValueError('lastTurn does not match the assessed turn')
            # score 는 여기서 못박지 않는다. 파서가 던지면 클레임 배치 전체가
            # 전송 오류로 돌고 같은 이벤트를 영원히 다시 클레임한다 — 정수가 아닌
            # 점수는 적용 경로에서 해당 이벤트만 격리한다(루프 보호).
        else:
            if type(data['admissionClosed']) is not bool:
                raise ValueError('admissionClosed must be boolean')
            for name in ('usedTurns','assessedThroughTurn'):
                _integer(data[name], name)
            for name in ('turnLimit','cutoffTurn'):
                if data[name] is not None:
                    _integer(data[name], name)
            _identifier(data['status'], 'status')
            _identifier(data['contentRef'], 'contentRef')
        digest = hashlib.sha256(canonical_json(data).encode('utf-8')).hexdigest()
        if supplied_digest is not None and supplied_digest != digest:
            raise ValueError('run event digest mismatch')
        data['digest'] = digest
        serialized = canonical_json(data)
        if len(serialized.encode('utf-8')) > MAX_EVENT_BYTES:
            raise ValueError('run event exceeds 16KiB')
        return cls(serialized)

    def to_wire(self) -> dict:
        return json.loads(self._wire_json)


class RunEventTransportError(ReasonedError, UpstreamFailure):
    """chat-svc run 이벤트 수신함 호출이 실패했다. 소비 워커가 잡아 다음 바퀴에 다시 한다."""

    code = "RUN_EVENT_TRANSPORT_FAILED"


@dataclass(frozen=True, slots=True)
class ClaimedRunEvent:
    event: RunEventV1
    claim_token: str
    claim_deadline: datetime

    def acknowledgement(self):
        data = self.event.to_wire()
        return dict(eventId=data['eventId'], claimToken=self.claim_token,
                    schemaVersion=1, digest=data['digest'])


async def _request(chat: ChatSvcClients, path, body, *, max_bytes=limits.MAX_RESPONSE_BYTES):
    # Share the existing bounded authenticated REST transport and reserved
    # finalization HTTP capacity; no additional HTTP connection pool.
    from app.services.character.chat_svc_lifecycle import _request as request, LifecycleTransportError
    try:
        return await request(chat, path, body, max_bytes=max_bytes)
    except LifecycleTransportError as exc:
        raise RunEventTransportError('run event transport unavailable') from exc


async def claim_events(chat: ChatSvcClients, *, limit=limits.MAX_BATCH_ITEMS):
    if type(limit) is not int or not 1 <= limit <= limits.MAX_BATCH_ITEMS:
        raise ValueError('claim limit must be 1..20')
    body = await _request(chat, '/internal/run-events:claim', {'limit': limit})
    try:
        if set(body) != {'events'} or not isinstance(body['events'], list) or len(body['events']) > limit:
            raise ValueError('invalid claim envelope')
        result = []
        for value in body['events']:
            if set(value) != {'event', 'claimToken', 'claimDeadline'}:
                raise ValueError('invalid event claim')
            _identifier(value['claimToken'], 'claimToken')
            deadline = datetime.fromisoformat(value['claimDeadline'].replace('Z', '+00:00'))
            if deadline.utcoffset() != timedelta(0):
                raise ValueError('claim deadline must be UTC')
            result.append(ClaimedRunEvent(RunEventV1.parse(value['event']), value['claimToken'], deadline))
        return result
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise RunEventTransportError('invalid run event claim') from exc


async def ack_event(chat: ChatSvcClients, reference):
    body = await _request(chat, '/internal/run-events:ack', reference)
    if set(body) != {'acknowledged'} or type(body['acknowledged']) is not bool:
        raise RunEventTransportError('invalid run event acknowledgement')
    return body['acknowledged']


async def ack_events(chat: ChatSvcClients, references):
    """ACK a bounded batch, returning only ids proven for the submitted leases."""
    if not references:
        return ()
    if len(references) > limits.MAX_BATCH_ITEMS:
        raise ValueError('ack batch must be 1..20')
    expected = {reference['eventId'] for reference in references}
    if len(expected) != len(references):
        raise ValueError('duplicate event acknowledgement')
    body = await _request(chat, '/internal/run-events:ackBatch', {'acks': list(references)})
    if not isinstance(body, dict) or set(body) != {'acknowledged'}:
        raise RunEventTransportError('invalid run event acknowledgement')
    acknowledged = body['acknowledged']
    if (not isinstance(acknowledged, list)
            or any(type(value) is not str or value not in expected for value in acknowledged)
            or len(set(acknowledged)) != len(acknowledged)):
        raise RunEventTransportError('invalid run event acknowledgement')
    return tuple(acknowledged)


async def release_event(chat: ChatSvcClients, reference, *, retry_after_seconds):
    if type(retry_after_seconds) is not int or not 1 <= retry_after_seconds <= 60:
        raise ValueError('release retry must be 1..60 seconds')
    body = await _request(chat, '/internal/run-events:release', {
        **reference, 'retryAfterSeconds': retry_after_seconds,
    })
    if set(body) != {'released'} or type(body['released']) is not bool:
        raise RunEventTransportError('invalid run event release')
    return body['released']


REFERENCE_FIELDS = {'ownerId', 'runId', 'jobId', 'attempt', 'terminalEventId'}
MANIFEST_FIELDS = REFERENCE_FIELDS | {'clientMessageId', 'turnNo', 'executionMode', 'kind'}


def validate_manifest(manifest, event):
    if not isinstance(manifest, dict) or set(manifest) != MANIFEST_FIELDS:
        raise ValueError('invalid generation manifest fields')
    for field in REFERENCE_FIELDS | {'clientMessageId'}:
        if field != 'attempt':
            _identifier(manifest[field], field)
    if ({field: manifest[field] for field in REFERENCE_FIELDS}
        != {field: event[field] for field in REFERENCE_FIELDS}):
        raise ValueError('generation manifest identity conflicts')
    if type(manifest['attempt']) is not int or not 1 <= manifest['attempt'] <= 2**31 - 1:
        raise ValueError('generation manifest attempt invalid')
    terminal = manifest['terminalEventId']
    if (not terminal.isascii() or not terminal.isdecimal() or len(terminal) > 19
        or not 0 < int(terminal) <= 2**63 - 1 or str(int(terminal)) != terminal):
        raise ValueError('generation manifest terminal invalid')
    _integer(manifest['turnNo'], 'turnNo')
    if manifest['turnNo'] != event['turnNo']:
        raise ValueError('generation manifest turn conflicts')
    if manifest['executionMode'] not in {'inline', 'worker'} or manifest['kind'] not in {'OPENING', 'MESSAGE'}:
        raise ValueError('generation manifest operation invalid')
    if (manifest['kind'] == 'OPENING') != (manifest['turnNo'] == 0):
        raise ValueError('generation manifest operation conflicts')


async def resolve_events(chat: ChatSvcClients, events):
    if not 1 <= len(events) <= limits.MAX_BATCH_ITEMS:
        raise ValueError('resolve batch must contain 1..20 events')
    data = [event.to_wire() for event in events]
    if any(item['eventKind'] != 'GENERATION_TERMINAL' for item in data):
        raise ValueError('only generation receipts have manifests')
    references = [{field: item[field] for field in REFERENCE_FIELDS} for item in data]
    body = {'references': references}
    if len({canonical_json(item) for item in references}) != len(references):
        raise ValueError('duplicate manifest reference')
    if len(canonical_json(body).encode('utf-8')) > limits.MAX_ITEM_BYTES:
        raise RunEventTransportError('resolve request exceeds byte bound')
    response = await _request(chat, '/internal/run-events:resolve', body, max_bytes=64 * 1024)
    try:
        if (not isinstance(response, dict) or set(response) != {'manifests'}
            or not isinstance(response['manifests'], list) or len(response['manifests']) != len(events)):
            raise ValueError('invalid manifest envelope')
        for manifest, item in zip(response['manifests'], data, strict=True):
            validate_manifest(manifest, item)
        return response['manifests']
    except (ValueError, TypeError, KeyError) as exc:
        raise RunEventTransportError('invalid canonical generation manifest') from exc
