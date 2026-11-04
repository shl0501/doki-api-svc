"""구글 Play 조회 클라이언트(HTTP 모킹)와 설정 값 해석."""

from __future__ import annotations

import base64
import json
from decimal import Decimal

import httpx
import pytest

from app.services import app_settings
from app.services.payment.iap.errors import (
    IapInvalidPurchase,
    IapNotConfigured,
    IapStoreUnavailable,
)
from app.services.payment.iap.google import (
    GooglePlayClient,
    load_service_account_info,
    price_from_order,
)


class StaticToken:
    async def token(self) -> str:
        return "access-token"


def _client(handler) -> GooglePlayClient:
    return GooglePlayClient(
        package_name="com.dokilabs.android",
        token_source=StaticToken(),
        http=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


async def test_get_product_purchase_calls_the_play_api_with_bearer_token():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        return httpx.Response(200, json={"purchaseState": 0, "orderId": "GPA.1"})

    body = await _client(handler).get_product_purchase("credits_110", "tok/with+chars")

    assert body["orderId"] == "GPA.1"
    assert seen["auth"] == "Bearer access-token"
    assert seen["url"] == (
        "https://androidpublisher.googleapis.com/androidpublisher/v3/applications/"
        "com.dokilabs.android/purchases/products/credits_110/tokens/tok%2Fwith%2Bchars"
    )


@pytest.mark.parametrize("status", [400, 404, 410])
async def test_unknown_token_is_an_invalid_purchase(status):
    client = _client(lambda request: httpx.Response(status, json={"error": {}}))
    with pytest.raises(IapInvalidPurchase):
        await client.get_product_purchase("credits_110", "tok")


@pytest.mark.parametrize("status", [401, 403, 500, 503])
async def test_permission_or_server_errors_are_store_unavailable(status):
    client = _client(lambda request: httpx.Response(status, text="nope"))
    with pytest.raises(IapStoreUnavailable):
        await client.get_product_purchase("credits_110", "tok")


async def test_transport_error_is_store_unavailable():
    def handler(request):
        raise httpx.ConnectError("down")

    with pytest.raises(IapStoreUnavailable):
        await _client(handler).get_product_purchase("credits_110", "tok")


def test_service_account_must_be_base64_json_of_a_service_account():
    info = {"type": "service_account", "client_email": "x@y.iam.gserviceaccount.com"}
    encoded = base64.b64encode(json.dumps(info).encode()).decode()
    assert load_service_account_info(encoded) == info
    with pytest.raises(IapNotConfigured):
        load_service_account_info(json.dumps(info))  # 원문 JSON 은 받지 않는다(base64 로 정했다)
    with pytest.raises(IapNotConfigured):
        load_service_account_info(base64.b64encode(b'{"type":"authorized_user"}').decode())


def test_iap_products_setting_parses_and_rejects_ambiguous_mappings():
    parse = app_settings.IAP_PRODUCTS.parse
    assert parse('{"ios":{"5":"a"},"android":{"5":"b","201":"c"}}') == {
        "ios": {5: "a"},
        "android": {5: "b", 201: "c"},
    }
    assert parse("{}") == {"ios": {}, "android": {}}
    for bad in (
        '{"web":{}}',
        '{"ios":{"5":"a","6":"a"}}',
        '{"ios":{"0":"a"}}',
        '{"ios":{"x":"a"}}',
        '{"ios":{"5":""}}',
        "[]",
    ):
        with pytest.raises(ValueError):
            parse(bad)


async def test_get_order_calls_the_orders_api():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"orderId": "GPA.1", "total": {"currencyCode": "KRW"}})

    body = await _client(handler).get_order("GPA.1")

    assert body["orderId"] == "GPA.1"
    assert seen["url"] == (
        "https://androidpublisher.googleapis.com/androidpublisher/v3/applications/"
        "com.dokilabs.android/orders/GPA.1"
    )


@pytest.mark.parametrize("status", [403, 404, 500])
async def test_order_lookup_failures_are_store_unavailable(status):
    client = _client(lambda request: httpx.Response(status, text="nope"))
    with pytest.raises(IapStoreUnavailable):
        await client.get_order("GPA.1")


@pytest.mark.parametrize(
    ("total", "expected"),
    [
        ({"currencyCode": "KRW", "units": "50000"}, ("KRW", Decimal("50000"))),
        ({"currencyCode": "INR", "units": "19", "nanos": 900000000}, ("INR", Decimal("19.9"))),
        ({"currencyCode": "USD", "nanos": 990000000}, ("USD", Decimal("0.99"))),
        (None, (None, None)),
    ],
)
def test_price_from_order_reads_the_money_total(total, expected):
    assert price_from_order({"total": total} if total else {}) == expected


async def test_subscription_read_and_ack_are_separate_from_consume():
    seen = []
    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"subscriptionState": "SUBSCRIPTION_STATE_ACTIVE"} if request.method == "GET" else {})
    client = _client(handler)
    await client.get_subscription("tok/plus+")
    await client.acknowledge_subscription("ping_daily", "tok/plus+")
    assert str(seen[0].url).endswith("/purchases/subscriptionsv2/tokens/tok%2Fplus%2B")
    assert str(seen[1].url).endswith("/purchases/subscriptions/ping_daily/tokens/tok%2Fplus%2B:acknowledge")
    assert seen[1].method == "POST"
    assert seen[1].headers["authorization"] == "Bearer access-token"
    assert json.loads(seen[1].content) == {}
    assert all("consume" not in str(request.url) for request in seen)


@pytest.mark.parametrize("status", [400, 404, 410])
async def test_invalid_subscription_token(status):
    with pytest.raises(IapInvalidPurchase):
        await _client(lambda _: httpx.Response(status)).get_subscription("bad")


@pytest.mark.parametrize("status", [401, 403, 500, 503])
async def test_subscription_ack_failure_remains_retryable(status):
    with pytest.raises(IapStoreUnavailable):
        await _client(lambda _: httpx.Response(status)).acknowledge_subscription("ping_daily", "tok")


@pytest.mark.parametrize("failure", [409, 500, "lost_response"])
async def test_ack_error_is_recovered_only_when_google_confirms_acknowledged(failure):
    methods = []
    def handler(request):
        methods.append(request.method)
        if request.method == "POST":
            if failure == "lost_response":
                raise httpx.ReadTimeout("response lost", request=request)
            return httpx.Response(failure)
        return httpx.Response(200, json={"acknowledgementState": "ACKNOWLEDGEMENT_STATE_ACKNOWLEDGED"})
    await _client(handler).acknowledge_subscription("ping_plus", "secret-purchase-token")
    assert methods == ["POST", "GET"]


async def test_ack_conflict_while_pending_retries_without_requiring_app_refresh():
    methods = []
    def handler(request):
        methods.append(request.method)
        if methods == ["POST"]:
            return httpx.Response(409)
        if request.method == "GET":
            return httpx.Response(200, json={"acknowledgementState": "ACKNOWLEDGEMENT_STATE_PENDING"})
        return httpx.Response(200, json={})
    await _client(handler).acknowledge_subscription("ping_plus", "tok")
    assert methods == ["POST", "GET", "POST"]


@pytest.mark.parametrize("body", [{}, {"acknowledgementState": "ACKNOWLEDGEMENT_STATE_PENDING"}])
async def test_ack_never_claims_success_without_confirmation(body, caplog):
    methods = []
    def handler(request):
        methods.append(request.method)
        return httpx.Response(200, json=body) if request.method == "GET" else httpx.Response(409)
    with pytest.raises(IapStoreUnavailable):
        await _client(handler).acknowledge_subscription("ping_plus", "secret-purchase-token")
    assert methods == ["POST", "GET", "POST", "GET"]
    assert "secret-purchase-token" not in caplog.text
    assert "access-token" not in caplog.text


async def test_voided_list_reads_every_page_with_subscriptions_included():
    from datetime import datetime, timezone
    from urllib.parse import parse_qs, urlsplit
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = urlsplit(str(request.url))
        query = parse_qs(url.query)
        seen.append((url.path, query))
        if "token" not in query:
            return httpx.Response(200, json={"voidedPurchases": [{"purchaseToken": "a", "orderId": "GPA.1"}],
                                             "tokenPagination": {"nextPageToken": "next"}})
        return httpx.Response(200, json={"voidedPurchases": [{"purchaseToken": "b", "orderId": "GPA.2"}]})

    start = datetime(2026, 10, 6, tzinfo=timezone.utc)
    items = await _client(handler).list_voided_purchases(start_time=start)

    assert [item["orderId"] for item in items] == ["GPA.1", "GPA.2"]
    assert seen[0][0] == "/androidpublisher/v3/applications/com.dokilabs.android/purchases/voidedpurchases"
    assert seen[0][1]["type"] == ["1"] and seen[0][1]["startTime"] == [str(int(start.timestamp() * 1000))]
    assert seen[1][1]["token"] == ["next"]


@pytest.mark.parametrize("status", [403, 500])
async def test_voided_list_failure_is_store_unavailable(status):
    from datetime import datetime, timezone
    client = _client(lambda request: httpx.Response(status, text="nope"))
    with pytest.raises(IapStoreUnavailable):
        await client.list_voided_purchases(start_time=datetime.now(timezone.utc))
