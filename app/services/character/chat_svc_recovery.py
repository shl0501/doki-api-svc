"""Bounded exact-attempt receipt recovery and attempt fencing over internal Chat routes."""
from app.services.character.chat_svc_http import ChatSvcClients
import json

from app.services.character import chat_svc_limits as limits
from app.services.character.chat_svc_batch import MAX_BATCH_RESPONSE_BYTES
from app.services.character.chat_svc_events import RunEventV1
from app.services.character.chat_svc_lifecycle import LifecycleTransportError, _request


class RecoveryTransportError(LifecycleTransportError):
    pass


def validate_reference(ref):
    if not isinstance(ref, dict) or set(ref) != {
        'ownerId', 'runId', 'jobId', 'attempt', 'clientMessageId', 'executionMode',
    }:
        raise ValueError('invalid recovery reference')
    if any(type(ref[key]) is not str or not 1 <= len(ref[key]) <= 128
           for key in ('ownerId', 'runId', 'jobId', 'clientMessageId')):
        raise ValueError('invalid recovery identity')
    if type(ref['attempt']) is not int or not 1 <= ref['attempt'] <= 2**31-1:
        raise ValueError('invalid recovery attempt')
    if type(ref['executionMode']) is not str or ref['executionMode'] not in {'inline', 'worker'}:
        raise ValueError('invalid recovery mode')


async def recover_generations(chat: ChatSvcClients, references):
    if not 1 <= len(references) <= limits.MAX_BATCH_ITEMS:
        raise ValueError('recovery batch must contain 1..20 references')
    for ref in references:
        validate_reference(ref)
    encoded = [json.dumps(ref, sort_keys=True) for ref in references]
    if len(set(encoded)) != len(encoded):
        raise ValueError('duplicate recovery reference')
    body = {'references': references}
    if len(json.dumps(body, ensure_ascii=False).encode()) > limits.MAX_ITEM_BYTES:
        raise ValueError('recovery request too large')
    try:
        response = await _request(chat, '/internal/generations:recover', body, max_bytes=limits.MAX_RESPONSE_BYTES)
        items = response.get('results')
        if set(response) != {'results'} or not isinstance(items, list) or len(items) != len(references):
            raise ValueError('invalid recovery envelope')
        results = []
        for ref, item in zip(references, items, strict=True):
            if not isinstance(item, dict) or set(item) != {'reference', 'runEvent', 'errorCode'}:
                raise ValueError('invalid recovery item')
            validate_reference(item['reference'])
            if item['reference'] != ref:
                raise ValueError('recovery reference mismatch')
            error = item['errorCode']
            if error not in {None, 'GENERATION_NOT_FOUND', 'GENERATION_IDENTITY_CONFLICT', 'GENERATION_RECEIPT_UNAVAILABLE'}:
                raise ValueError('invalid recovery error')
            if item['runEvent'] is not None and not isinstance(item['runEvent'], dict):
                raise ValueError('invalid recovery receipt')
            event = RunEventV1.parse(item['runEvent']) if item['runEvent'] is not None else None
            if event is not None:
                wire = event.to_wire()
                if error is not None or wire['eventKind'] != 'GENERATION_TERMINAL' or any(
                    wire[key] != ref[key] for key in ('ownerId', 'runId', 'jobId', 'attempt')
                ):
                    raise ValueError('recovery receipt mismatch')
            results.append((event, error))
        return results
    except (ValueError, TypeError, KeyError, LifecycleTransportError) as exc:
        raise RecoveryTransportError('generation recovery unavailable') from exc


async def fence_generation(chat: ChatSvcClients, member_id, run_id, client_message_id, *, target_attempt,
                           operation_kind, user_message_fingerprint=None):
    """Settle one attempt Chat never acknowledged; read it like `generation_result`.

    Chat either returns the attempt it already admitted, unchanged, or closes it
    as retryable `GENERATION_NOT_ADMITTED` so a late admission cannot start it.
    `(None, None)` is a transport failure: nothing is known and the turn stays.
    """
    if type(target_attempt) is not int or not 1 <= target_attempt <= 2**31-1:
        raise ValueError('invalid fence attempt')
    if operation_kind not in {'message', 'opening'}:
        raise ValueError('invalid fence operation')
    if (operation_kind == 'message') is (user_message_fingerprint is None):
        raise ValueError('a message fence needs exactly its fingerprint')
    body = dict(ownerId=str(member_id), runId=run_id, clientMessageId=client_message_id,
                targetAttempt=target_attempt, operationKind=operation_kind)
    if user_message_fingerprint is not None:
        body['userMessageFingerprint'] = user_message_fingerprint
    try:
        result, status = await _request(chat, '/internal/generations:fence', body,
            expected_status=(200, 404, 409), with_status=True, max_bytes=MAX_BATCH_RESPONSE_BYTES)
    except LifecycleTransportError:
        return None, None
    return (200, result) if status == 200 else (status, None)
