"""심사용 결제 페이지.

페이지 자체는 우리 API 만 부르므로 검증할 로직이 없다. 대신 **닫혀 있어야 할 때
닫혀 있는지**를 본다 — 게스트 로그인으로 아무나 주문을 만들 수 있는 페이지라,
심사가 끝난 뒤 켜진 채로 남으면 안 된다.
"""

import pytest

from app.config import get_settings


@pytest.fixture
def demo_on(monkeypatch):
    monkeypatch.setattr(
        get_settings(), "portone_checkout_demo_enabled", True, raising=False
    )


def test_flag_defaults_to_off():
    """기본값은 꺼짐이다. 켜는 것을 잊는 쪽이 아니라 끄는 것을 잊는 쪽이 안전하다.

    `get_settings()` 가 아니라 **모델 기본값**을 본다 — 개발자의 `.env` 가 켜 두면
    그 기계에서만 이 테스트가 통과하지 않는 일이 생긴다.
    """
    from app.config import Settings

    assert Settings.model_fields["portone_checkout_demo_enabled"].default is False


async def test_page_is_404_when_disabled(client, monkeypatch):
    monkeypatch.setattr(
        get_settings(), "portone_checkout_demo_enabled", False, raising=False
    )
    response = await client.get("/checkout")
    assert response.status_code == 404


async def test_page_opens_when_enabled(client, demo_on):
    response = await client.get("/checkout")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")


async def test_page_calls_our_api_not_portone_directly(client, demo_on):
    """결제창 호출 외에 포트원을 직접 부르면 금액을 클라이언트가 정하게 된다."""
    body = (await client.get("/checkout")).text
    assert "/api/v1/payments/prepare" in body
    assert "/api/v1/payments/${paymentId}/complete" in body
    assert "api.portone.io" not in body


async def test_page_never_embeds_the_api_secret(client, demo_on, monkeypatch):
    """페이지는 누구나 열 수 있다. 시크릿이 한 글자라도 실리면 안 된다."""
    monkeypatch.setattr(
        get_settings(), "portone_api_secret", "super-secret-value", raising=False
    )
    body = (await client.get("/checkout")).text
    assert "super-secret-value" not in body
    assert "portone_api_secret" not in body


async def test_page_only_asks_for_buyer_contact(client, demo_on):
    """카드번호·주민번호는 포트원 SDK 창이 받는다. 이 페이지가 받는 것은 이메일뿐이다.

    이메일·휴대폰·이름 칸이 있는 이유는 KG이니시스 V2 일반결제가 **셋 다** 요구하기
    때문이다 — 하나라도 없으면 결제창이 뜨기 전에 SDK 가 거절한다
    ("구매자 이메일/휴대폰 번호/이름은 필수 입력입니다").

    입력 타입을 통째로 세는 이유는, 카드 필드 이름을 하나씩 나열하면 새 이름이
    생겼을 때 조용히 통과하기 때문이다.
    """
    import re

    body = (await client.get("/checkout")).text
    types = sorted(re.findall(r'<input[^>]*type="([a-z]+)"', body))
    assert types == ["email", "tel", "text"], f"구매자 정보 말고 다른 입력칸이 생겼다: {types}"
    assert "<form" not in body
