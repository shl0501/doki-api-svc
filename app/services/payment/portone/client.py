"""포트원 V2 REST API 호출기.

이 모듈만 포트원과 말한다. 인증 헤더·storeId 주입·타임아웃·에러 분류를 전부 여기서
끝내고, 위쪽(결제 서비스)에는 파싱된 dict 아니면 예외만 올려보낸다.

## 나이스페이 어댑터와 결정적으로 다른 점

**서명을 만들지 않는다.** 나이스페이는 요청마다 `signData` 를 조립해야 했고 그
조립 순서가 엔드포인트마다 달라 `signature.py` 가 통째로 필요했다. 포트원은
`Authorization: PortOne <시크릿>` 헤더 하나다. 서명 계산이 남는 곳은 **웹훅 수신**
뿐이고 그건 `webhook_signature.py` 에 있다.

**승인 호출이 없다.** 나이스페이는 결제창 인증 뒤 우리가 `approve` 를 불러야 돈이
빠졌다. 포트원 V2 는 결제창에서 이미 승인까지 끝나 있고, 서버는 `get_payment` 으로
**확인만** 한다. 그래서 일반 결제 경로에는 "승인 요청을 보냈는데 응답을 못 받았다"
는 위험 구간이 없다 — 조회는 몇 번을 다시 해도 안전하다.

돈이 서버 호출로 움직이는 곳은 `pay_with_billing_key` 하나뿐이다. 거기서만
`PortOneTransportError` 가 "결과를 모른다"는 뜻이 된다.

## 테스트 모드는 도메인이 아니라 채널로 가른다

나이스페이는 샌드박스 도메인이 따로 있었다(`sandbox-api.nicepay.co.kr`). 포트원은
운영·테스트가 **같은 `api.portone.io`** 를 쓰고 채널(`channelKey`)로 갈린다.
그래서 base_url 로 테스트 여부를 판정하는 코드를 두지 않는다 — 판정할 수 없다.
"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

import httpx

from app.config import Settings
from app.services.payment.portone.errors import (
    PortOneApiError,
    PortOneNotConfigured,
    PortOneTransportError,
)

logger = logging.getLogger(__name__)


class PortOneClient:
    """`httpx.AsyncClient` 를 주입받고 소유하지 않는다.

    이 레포의 다른 외부 호출(`chat_svc_http.py`·`upstream.py`)과 같은 규약이다.
    None 이면 호출마다 일회용 클라이언트를 연다 — lifespan 이 돌지 않는 테스트용
    폴백이다.
    """

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None):
        self._settings = settings
        self._client = client

    # ── 조립 ──────────────────────────────────────────────────────

    @property
    def store_id(self) -> str:
        return self._settings.portone_store_id.strip()

    @property
    def channel_key(self) -> str:
        """단건 결제용 채널."""
        return self._settings.portone_channel_key.strip()

    @property
    def billing_channel_key(self) -> str:
        """정기결제용 채널. 계약이 따로 돌아 단건 것과 다를 수 있다(config 설명 참고)."""
        return self._settings.portone_billing_channel_key.strip()

    @property
    def _secret(self) -> str:
        return self._settings.portone_api_secret.strip()

    def _require_keys(self) -> None:
        if not self._secret:
            raise PortOneNotConfigured("PORTONE_API_SECRET 이 설정되지 않았다")

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"PortOne {self._secret}",
            "Content-Type": "application/json",
        }

    def _with_store(self, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """storeId 는 거의 모든 호출에 붙는다. 빠뜨리면 다른 상점의 건을 보게 된다."""
        merged = dict(params or {})
        if self.store_id:
            merged.setdefault("storeId", self.store_id)
        return merged

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """호출하고 JSON 을 돌려준다. 2xx 가 아니면 예외로 바꾼다.

        나이스페이와 달리 성공·실패가 **HTTP 상태코드**로 갈린다. 5xx 와 통신 실패는
        "모른다"(Transport), 4xx 는 "확실한 실패"(Api)다.
        """
        self._require_keys()
        url = f"{self._settings.portone_base_url.rstrip('/')}{path}"
        timeout = self._settings.portone_timeout_seconds
        try:
            if self._client is not None:
                response = await self._client.request(
                    method,
                    url,
                    params=params,
                    json=json_body,
                    headers=self._headers(),
                    timeout=timeout,
                )
            else:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    response = await client.request(
                        method, url, params=params, json=json_body, headers=self._headers()
                    )
        except httpx.HTTPError as exc:
            # 여기서 끝내지 않는다 — 위쪽이 결제조회로 확인해야 한다.
            raise PortOneTransportError(f"portone request failed: {path}: {exc}") from exc

        if response.status_code >= 500:
            raise PortOneTransportError(f"portone {response.status_code} on {path}")

        try:
            payload = response.json()
        except ValueError as exc:
            if response.is_success:
                # 204 처럼 본문이 없는 성공. 빈 dict 로 통일한다.
                return {}
            raise PortOneTransportError(f"portone returned non-JSON on {path}") from exc

        if not isinstance(payload, dict):
            raise PortOneTransportError(f"portone returned non-object on {path}")

        if not response.is_success:
            raise PortOneApiError(
                str(payload.get("type") or "UNKNOWN"),
                str(payload.get("message") or ""),
                status_code=response.status_code,
                payload=payload,
            )
        return payload

    # ── 일반 결제 ─────────────────────────────────────────────────

    async def pre_register_payment(
        self, *, payment_id: str, total_amount: int, currency: str
    ) -> dict[str, Any]:
        """`POST /payments/{paymentId}/pre-register` — 금액을 포트원에 미리 못 박는다.

        이걸 걸어 두면 결제창이 다른 금액으로 요청해도 포트원이 거절한다. 우리도
        결제 후에 금액을 대조하지만(`complete.py`), 그건 **돈이 빠진 뒤**의 확인이라
        되돌리는 비용이 든다. 사전등록은 애초에 빠지지 않게 막는다.
        """
        payload = await self._request(
            "POST",
            f"/payments/{quote(payment_id, safe='')}/pre-register",
            json_body=self._with_store({"totalAmount": total_amount, "currency": currency}),
        )
        logger.info("portone pre-register paymentId=%s amount=%s", payment_id, total_amount)
        return payload

    async def get_payment(self, *, payment_id: str) -> dict[str, Any]:
        """`GET /payments/{paymentId}` — 결제 단건 조회.

        일반 결제에서 **이것이 유일한 진실**이다. 결제창이 클라이언트를 통해 돌려준
        값은 사용자가 고칠 수 있으므로 아무것도 믿지 않고 여기서 다시 읽는다.
        """
        return await self._request(
            "GET",
            f"/payments/{quote(payment_id, safe='')}",
            params=self._with_store(),
        )

    async def cancel_payment(
        self, *, payment_id: str, reason: str, amount: int | None = None
    ) -> dict[str, Any]:
        """`POST /payments/{paymentId}/cancel`. `amount` 를 빼면 전액취소다."""
        body: dict[str, Any] = self._with_store({"reason": reason})
        if amount is not None:
            body["amount"] = amount
        payload = await self._request(
            "POST", f"/payments/{quote(payment_id, safe='')}/cancel", json_body=body
        )
        logger.info("portone cancel paymentId=%s amount=%s", payment_id, amount)
        return payload

    # ── 정기결제(빌링) ────────────────────────────────────────────

    async def get_billing_key_info(self, *, billing_key: str) -> dict[str, Any]:
        """`GET /billing-keys/{billingKey}` — 빌링키 단건 조회.

        클라이언트가 발급받아 보내온 빌링키가 **정말 우리 상점의 것인지**를 여기서
        확인한다. 카드 표시값(발급사·마스킹 번호)도 이 응답에서 가져온다.
        """
        return await self._request(
            "GET",
            f"/billing-keys/{quote(billing_key, safe='')}",
            params=self._with_store(),
        )

    async def delete_billing_key(
        self, *, billing_key: str, reason: str | None = None
    ) -> dict[str, Any]:
        """`DELETE /billing-keys/{billingKey}` — 포트원 쪽에서도 없앤다.

        나이스페이와 달리 파라미터가 **쿼리스트링**이다(본문이 아니다).
        """
        params = self._with_store()
        if reason:
            params["reason"] = reason
        return await self._request(
            "DELETE", f"/billing-keys/{quote(billing_key, safe='')}", params=params
        )

    async def pay_with_billing_key(
        self,
        *,
        payment_id: str,
        billing_key: str,
        order_name: str,
        amount: int,
        currency: str,
        customer_id: str | None = None,
        customer_email: str | None = None,
    ) -> dict[str, Any]:
        """`POST /payments/{paymentId}/billing-key` — 저장된 빌링키로 바로 결제한다.

        **이 호출이 성공한 순간 고객의 카드에서 돈이 빠진다.** 이 어댑터에서 돈을
        움직이는 유일한 메서드다. 타임아웃이 나면 승인 여부를 모르므로 호출자는
        실패로 단정하지 말고 `get_payment` 으로 확인해야 한다.
        """
        body: dict[str, Any] = self._with_store(
            {
                "billingKey": billing_key,
                "orderName": order_name,
                "amount": {"total": amount},
                "currency": currency,
            }
        )
        # 빌링키로 긁는 것이므로 **정기결제 채널**이다. 단건 채널을 쓰면 계약이
        # 갈린 시점에 거절당한다.
        if self.billing_channel_key:
            body["channelKey"] = self.billing_channel_key
        # KG이니시스는 구매자 이메일을 요구한다 — 결제창 경로에서 "구매자 이메일은
        # 필수 입력입니다"로 막히는 것과 같은 규칙이 API 결제에도 걸린다.
        customer: dict[str, Any] = {}
        if customer_id:
            customer["id"] = customer_id
        if customer_email:
            customer["email"] = customer_email
        if customer:
            body["customer"] = customer
        payload = await self._request(
            "POST", f"/payments/{quote(payment_id, safe='')}/billing-key", json_body=body
        )
        logger.info("portone billing-key pay paymentId=%s amount=%s", payment_id, amount)
        return payload

    # ── 본인인증 ──────────────────────────────────────────────────

    async def get_identity_verification(
        self, *, identity_verification_id: str
    ) -> dict[str, Any]:
        """`GET /identity-verifications/{id}` — 본인인증 단건 조회.

        결제와 같은 원칙이다. 클라이언트가 "인증됐다"고 말하는 것은 믿지 않고
        포트원에 직접 물어 `status` 와 `verifiedCustomer` 를 읽는다.
        """
        return await self._request(
            "GET",
            f"/identity-verifications/{quote(identity_verification_id, safe='')}",
            params=self._with_store(),
        )
