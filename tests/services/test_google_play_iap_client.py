"""구글 Play 조회 클라이언트(HTTP 모킹)와 설정 값 해석."""

from __future__ import annotations

import base64
import json

import httpx
import pytest

from app.services import app_settings
from app.services.payment.iap.errors import (
    IapInvalidPurchase,
    IapNotConfigured,
    IapStoreUnavailable,
)
from app.services.payment.iap.google import GooglePlayClient, load_service_account_info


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
