"""Wire responses are bounded and verified before they become completion proof."""

import asyncio
import json

import httpx
import pytest

from app.config import Settings
from app.services.character import chat_svc_lifecycle as transport
from app.services.character.chat_svc_http import ChatSvcRest
from app.services.common.capacity import CapacityBudgets, install_budgets
from tests.test_call_lifecycle_commands import prepared, completion_for
from tests.chat_clients import same_chat

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def connection(monkeypatch):
    budgets = CapacityBudgets()
    install_budgets(budgets)
    clients = []

    def connect(handler):
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        clients.append(client)
        rest = ChatSvcRest(
            client,
            Settings(
                _env_file=None,
                chat_svc_base_url="http://chat.test",
                chat_svc_internal_token="unit-internal-token",
            ),
        )
        # 테스트가 넘길 chat-svc 묶음. 진입점이 하던 일을 fixture 가 한다.
        connect.chat = same_chat(rest)
        return budgets

    yield connect
    for client in clients:
        await client.aclose()
    install_budgets(None)


async def test_claim_is_service_authenticated_without_member_impersonation(
    db, connection
):
    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)

    def handler(request):
        assert request.headers["X-RQC-Internal-Token"] == "unit-internal-token"
        assert "X-User-Id" not in request.headers
        assert request.url.path == "/internal/lifecycle-completions:claim"
        return httpx.Response(
            200, json={"completions": [event.model_dump(mode="json")]}
        )

    connection(handler)
    assert await transport.claim_completions(connection.chat, limit=1) == (event,)


async def test_release_uses_exact_bounded_reference_contract(db, connection):
    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    reference = event.acknowledgement()

    def handler(request):
        assert request.headers["X-RQC-Internal-Token"] == "unit-internal-token"
        assert "X-User-Id" not in request.headers
        assert request.url.path == "/internal/lifecycle-completions:release"
        assert json.loads(request.content) == {"releases": [reference]}
        return httpx.Response(200, json={"released": [event.operationId]})

    connection(handler)
    assert await transport.release_references(connection.chat, (reference,)) == (event.operationId,)


@pytest.mark.parametrize(
    "response",
    [
        {"released": [], "extra": True},
        {"released": ["foreign-operation"]},
        {"released": ["duplicate", "duplicate"]},
        {"released": "operation"},
    ],
)
async def test_release_rejects_non_exact_responses(db, connection, response):
    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    connection(lambda _: httpx.Response(200, json=response))
    with pytest.raises(transport.LifecycleTransportError):
        await transport.release_references(connection.chat, (event.acknowledgement(),))


async def test_release_rejects_unbounded_or_non_exact_references(db, connection):
    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    reference = event.acknowledgement()
    connection(lambda _: pytest.fail("invalid release must not reach transport"))

    with pytest.raises(transport.LifecycleTransportError):
        await transport.release_references(connection.chat, tuple(reference for _ in range(21)))
    with pytest.raises(transport.LifecycleTransportError):
        await transport.release_references(connection.chat, ({**reference, "extra": True},))
    with pytest.raises(transport.LifecycleTransportError):
        await transport.release_references(connection.chat, ({**reference, "resultVersion": True},))


@pytest.mark.parametrize(
    "change", ["duplicate", "digest", "owner-missing", "version-bool", "extra-text"]
)
async def test_invalid_complete_batch_is_never_partially_returned(
    db, connection, change
):
    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    first = event.model_dump(mode="json")
    second = event.model_dump(mode="json")
    if change == "digest":
        second["resultDigest"] = "0" * 64
    if change == "owner-missing":
        second.pop("userId")
    if change == "version-bool":
        second["resultVersion"] = True
    if change == "extra-text":
        second["result"]["dialogue"] = "must not retain plaintext"
    connection(lambda _: httpx.Response(200, json={"completions": [first, second]}))
    with pytest.raises(transport.LifecycleTransportError):
        await transport.claim_completions(connection.chat)


async def test_decoded_byte_limit_closes_stream_before_unbounded_body(connection):
    class Chunks(httpx.AsyncByteStream):
        def __init__(self):
            self.sent = 0
            self.closed = False

        async def __aiter__(self):
            for _ in range(100):
                self.sent += 1
                yield b"x" * (128 * 1024)

        async def aclose(self):
            self.closed = True

    stream = Chunks()
    budgets = connection(
        lambda _: httpx.Response(200, stream=stream, headers={"Content-Length": "1"})
    )
    with pytest.raises(transport.LifecycleTransportError):
        await transport.claim_completions(connection.chat)
    assert stream.sent == 4 and stream.closed
    assert budgets.lanes["finalization"].active == 0


async def test_cancelled_transport_returns_capacity_after_response_close(connection):
    entered, release, closed = asyncio.Event(), asyncio.Event(), asyncio.Event()

    class Blocked(httpx.AsyncByteStream):
        async def __aiter__(self):
            entered.set()
            await release.wait()
            yield b'{"completions": []}'

        async def aclose(self):
            closed.set()

    budgets = connection(lambda _: httpx.Response(200, stream=Blocked()))
    task = asyncio.create_task(transport.claim_completions(connection.chat))
    await entered.wait()
    assert budgets.lanes["finalization"].active == 1
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert closed.is_set() and budgets.lanes["finalization"].active == 0


async def test_lifecycle_status_is_a_bounded_read_without_history(connection):
    from uuid import uuid4

    character, chapter = str(uuid4()), str(uuid4())
    value = {
        "runId": "run",
        "characterUid": character,
        "chapterUid": chapter,
        "status": "ACTIVE",
        "turnLimit": None,
        "usedTurns": 10000,
        "remainingTurns": None,
    }

    def handler(request):
        assert request.method == "GET"
        assert request.url.path == "/v1/runs/run/lifecycle-status"
        assert request.headers["X-User-Id"] == "1"
        return httpx.Response(200, json=value)

    connection(handler)
    status = await transport.read_status(connection.chat, 1, "run")
    assert status.usedTurns == 10000 and status.turnLimit is None


async def test_lifecycle_status_cannot_smuggle_full_history_or_wrong_run(connection):
    from uuid import uuid4

    value = {
        "runId": "wrong-run",
        "characterUid": str(uuid4()),
        "chapterUid": str(uuid4()),
        "status": "ACTIVE",
        "turnLimit": 10,
        "usedTurns": 1,
        "remainingTurns": 9,
    }
    connection(lambda _: httpx.Response(200, json=value))
    with pytest.raises(transport.LifecycleTransportError):
        await transport.read_status(connection.chat, 1, "expected")
    value["runId"] = "expected"
    value["messages"] = []
    with pytest.raises(transport.LifecycleTransportError):
        await transport.read_status(connection.chat, 1, "expected")


async def test_lifecycle_transport_preserves_callers_purpose(connection):
    from app.services.common.capacity import capacity_scope

    budgets = connection(lambda request: httpx.Response(200, json={"completions": []}))
    with capacity_scope("finalization", purpose="check"):
        await transport.claim_completions(connection.chat, limit=1)
    assert budgets.lanes["finalization"].events[-1].purpose == "check"


def _acceptance(body, state, **extra):
    return {
        "operationId": body["operationId"],
        "runId": None,
        "commandKind": body["commandKind"],
        "state": state,
        **extra,
    }


async def test_send_command_reads_the_barrier_202_and_the_settled_200(db, connection):
    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    responses = []

    def handler(request):
        assert request.url.path.endswith("/lifecycle")
        assert request.headers["X-User-Id"] == str(identity.member_id)
        return responses.pop(0)

    connection(handler)
    barrier = _acceptance(body, "WAITING_ASSESSMENT") | {"runId": identity.run_id}
    responses.append(httpx.Response(202, json=barrier))
    accepted = await transport.send_command(connection.chat, identity.member_id, identity.run_id, body)
    assert accepted == transport.CommandAcceptance("WAITING_ASSESSMENT", None)

    settled = _acceptance(body, "SUCCEEDED", completion=event.model_dump(mode="json")) | {
        "runId": identity.run_id
    }
    responses.append(httpx.Response(200, json=settled))
    accepted = await transport.send_command(connection.chat, identity.member_id, identity.run_id, body)
    assert accepted.state == "SUCCEEDED"
    assert accepted.completion == event


@pytest.mark.parametrize(
    "mutate",
    [
        # A 200 must carry the completion; the bare envelope is a 202 shape.
        lambda body, event: (200, _acceptance(body, "SUCCEEDED")),
        # A 202 must not carry one.
        lambda body, event: (202, _acceptance(body, "SUCCEEDED", completion=event)),
        # A settled response cannot be in any other state.
        lambda body, event: (200, _acceptance(body, "PENDING", completion=event)),
        # The completion must be the command that was sent.
        lambda body, event: (
            200,
            _acceptance(body, "SUCCEEDED", completion={**event, "operationId": "other-op"}),
        ),
        # And it must verify like any polled completion.
        lambda body, event: (
            200,
            _acceptance(body, "SUCCEEDED", completion={**event, "resultDigest": "0" * 64}),
        ),
    ],
)
async def test_send_command_rejects_a_settled_response_that_does_not_verify(
    db, connection, mutate
):
    identity, _, _, body = await prepared(db)
    event = (await completion_for(db, identity, body)).model_dump(mode="json")
    status, payload = mutate(body, event)
    payload["runId"] = identity.run_id
    connection(lambda request: httpx.Response(status, json=payload))
    with pytest.raises(transport.LifecycleTransportError):
        await transport.send_command(connection.chat, identity.member_id, identity.run_id, body)
