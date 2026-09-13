"""정기결제 채널이 단건 채널과 갈리는지.

일반결제와 정기결제는 **계약이 따로 돈다.** 정기결제는 카드사 심사가 더 붙어 늦게
열리므로, "단건은 되는데 정기는 아직" 인 구간이 실제로 존재한다. 채널을 하나만 두면
그 구간에서 카드 등록 창이 단건 채널로 열려 거절당하고, 사용자에게는 원인 없는
"카드 등록이 중단되었습니다" 로만 보인다.

그래서 여기서 보는 것은 값이 잘 담기는지가 아니라 **어느 경로가 어느 채널을 쓰는가**다.
"""

import httpx
import pytest

from app.config import get_settings
from app.services.payment.portone.client import PortOneClient

CHANNEL = "channel-one-time"
BILLING_CHANNEL = "channel-recurring"


@pytest.fixture
def settings(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "portone_api_secret", "secret", raising=False)
    monkeypatch.setattr(s, "portone_store_id", "store-1", raising=False)
    monkeypatch.setattr(s, "portone_channel_key", CHANNEL, raising=False)
    monkeypatch.setattr(s, "portone_billing_channel_key", BILLING_CHANNEL, raising=False)
    return s


def _recording_client(seen: dict):
    async def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = request.content.decode()
        return httpx.Response(200, json={"payment": {"pgTxId": "tx", "paidAt": None}})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_billing_charge_uses_the_recurring_channel(settings):
    """빌링키로 긁는 것은 정기결제다 — 단건 채널을 쓰면 계약이 갈린 순간 거절당한다."""
    seen: dict = {}
    async with _recording_client(seen) as http:
        client = PortOneClient(settings, http)
        await client.pay_with_billing_key(
            payment_id="order-1",
            billing_key="billing-key-1",
            order_name="크레딧 300",
            amount=3300,
            currency="KRW",
            customer_email="buyer@doki.test",
        )

    assert BILLING_CHANNEL in seen["body"]
    assert CHANNEL not in seen["body"], "단건 채널이 새어 들어갔다"


async def test_the_two_channels_are_read_from_different_settings(settings, monkeypatch):
    client = PortOneClient(settings, None)
    assert client.channel_key == CHANNEL
    assert client.billing_channel_key == BILLING_CHANNEL

    # 정기결제 계약만 아직인 상태. 단건은 그대로 살아 있어야 한다.
    monkeypatch.setattr(settings, "portone_billing_channel_key", "", raising=False)
    assert client.channel_key == CHANNEL
    assert client.billing_channel_key == ""
    assert settings.portone_enabled is True
    assert settings.portone_billing_enabled is False


async def test_billing_channel_alone_does_not_open_payment(settings, monkeypatch):
    """시크릿이 없으면 채널이 있어도 결제 자체가 닫힌다 — 게이트 순서를 못 박는다."""
    monkeypatch.setattr(settings, "portone_api_secret", "", raising=False)
    assert settings.portone_billing_enabled is False
