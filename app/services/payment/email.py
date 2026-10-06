"""결제 안내 메일 공급자. 현재 운영 어댑터는 AWS SES v2다."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Protocol

from app.services.payment.orders import CURRENCY_KRW
from app.services.payment.region import format_amount
from app.config import Settings


class PaymentEmailSender(Protocol):
    async def send_receipt(self, payload: dict[str, Any]) -> str: ...


@dataclass(frozen=True)
class SesPaymentEmailSender:
    settings: Settings

    async def send_receipt(self, payload: dict[str, Any]) -> str:
        return await asyncio.to_thread(self._send, payload)

    def _send(self, payload: dict[str, Any]) -> str:
        import boto3
        from botocore.config import Config

        client_kwargs: dict[str, Any] = {
            "region_name": self.settings.payment_email_region,
            # 기본 boto timeout은 worker lease보다 길 수 있다. lease가 먼저 풀리면
            # 다른 worker가 같은 메일을 겹쳐 보낼 수 있으므로 호출 상한을 lease 안에 둔다.
            "config": Config(
                connect_timeout=self.settings.payment_email_connect_timeout_seconds,
                read_timeout=self.settings.payment_email_read_timeout_seconds,
                retries={
                    "max_attempts": self.settings.payment_email_max_attempts,
                    "mode": "standard",
                },
            ),
        }
        if self.settings.aws_access_key_id.strip() and self.settings.aws_secret_access_key.strip():
            client_kwargs["aws_access_key_id"] = self.settings.aws_access_key_id.strip()
            client_kwargs["aws_secret_access_key"] = self.settings.aws_secret_access_key.strip()
        client = boto3.client("sesv2", **client_kwargs)
        paid = int(payload.get("paidCredit") or 0)
        bonus = int(payload.get("bonusCredit") or 0)
        amount = int(payload.get("amount") or 0)
        currency = str(payload.get("currency") or CURRENCY_KRW)
        receipt = str(payload.get("receiptUrl") or "").strip()
        lines = [
            f"{self.settings.service_display_name} 결제가 완료되었습니다.",
            "",
            f"상품: {payload.get('orderName') or '크레딧'}",
            f"결제금액: {format_amount(amount, currency)}",
            f"지급 크레딧: 유료 {paid:,} + 보너스 {bonus:,}",
            f"주문번호: {payload.get('paymentId') or ''}",
        ]
        if receipt:
            lines.extend(["", f"영수증: {receipt}"])
        response = client.send_email(
            FromEmailAddress=self.settings.payment_email_from.strip(),
            Destination={"ToAddresses": [str(payload["to"])]},
            Content={
                "Simple": {
                    "Subject": {
                        "Data": f"[{self.settings.service_display_name}] 결제 완료 안내",
                        "Charset": "UTF-8",
                    },
                    "Body": {"Text": {"Data": "\n".join(lines), "Charset": "UTF-8"}},
                }
            },
        )
        return str(response.get("MessageId") or "")


def build_payment_email_sender(settings: Settings) -> PaymentEmailSender | None:
    if not settings.payment_email_from.strip():
        return None
    return SesPaymentEmailSender(settings)
