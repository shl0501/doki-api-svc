"""모닝콜 전용 FCM 결과·만료 계약. HTTP 200은 기기 수신이 아닌 사업자 접수다."""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx

from app.services.member import push_send


@dataclass(frozen=True)
class DeliveryResult:
    accepted: bool = False
    retryable: bool = True
    code: str = "UNAVAILABLE"
    message_id: str | None = None
    invalid_token: bool = False
    retry_after_seconds: float = 0


def retry_after(value):
    if not value:
        return 0
    try:
        return max(0, int(value))
    except ValueError:
        try:
            return max(
                0,
                (
                    parsedate_to_datetime(value) - datetime.now(timezone.utc)
                ).total_seconds(),
            )
        except (TypeError, ValueError, OverflowError):
            return 0


class FCMSender:
    def __init__(self, settings):
        self.settings = settings
        self._client = None
        self._auth_lock = asyncio.Lock()

    async def aclose(self):
        if self._client is not None:
            await self._client.aclose()

    async def send(self, *, token, title, body, data, expires_at, quiet=False):
        """회차 푸시. `quiet` 면 이 기기의 기기 알람이 울리므로 소리 없이(passive) 보낸다."""

        def build(remaining):
            payload = push_send._build_message(token, title=title, body=body, data=data)
            message = payload["message"]
            # Android는 data message로 받아 앱이 만료·중복과 알림 채널을 처리한다.
            # 공통 notification이 있으면 배경에서는 SDK가 직접 표시해 앱 검증을 건너뛴다.
            alert = message.pop("notification")
            message["android"] = {
                "priority": "high",
                "ttl": f"{remaining}s",
            }
            message["webpush"] = {"headers": {"TTL": str(remaining)}, "notification": alert}
            aps = message["apns"]["payload"]["aps"]
            aps["alert"] = alert
            aps["category"] = "MORNING_CALL"
            if quiet:
                # 소리·화면 깨움 없이 알림 센터에만 둔다. 알람의 '받기'가 이 알림을 찾아
                # 수신 화면을 연다. Android·웹은 이 기기에 해당하지 않고 값도 바꾸지 않는다.
                aps.pop("sound", None)
                aps["interruption-level"] = "passive"
                message.setdefault("data", {})["device_alarm"] = "1"
            message["apns"]["headers"] = {
                "apns-push-type": "alert",
                "apns-priority": "10",
                "apns-expiration": str(int(expires_at.timestamp())),
                "apns-collapse-id": f"morning-call-{data['occurrence_id']}",
            }
            return payload

        return await self._deliver(expires_at, build)

    async def send_alarm_sync(self, *, token, expires_at):
        """일정이 바뀌었으니 기기 알람을 다시 맞추라는 조용한 푸시(iOS background).

        알림을 띄우지 않는다. iOS가 앱을 깨울지는 시스템이 정한다(보장 없음).
        """

        def build(remaining):
            return {
                "message": {
                    "token": token,
                    "data": {"type": "morning_call_sync"},
                    "apns": {
                        "headers": {
                            "apns-push-type": "background",
                            # background 푸시는 5만 허용된다. 10이면 APNs가 거부한다.
                            "apns-priority": "5",
                            "apns-expiration": str(int(expires_at.timestamp())),
                            "apns-collapse-id": "morning-call-sync",
                        },
                        "payload": {"aps": {"content-available": 1}},
                    },
                }
            }

        return await self._deliver(expires_at, build)

    async def send_missed(self, *, token, title, body, data, expires_at):
        """부재중 알림. 소리 없이 알림 센터에 남긴다.

        iOS 는 같은 푸시로 앱을 깨워(content-available) 아직 울리는 기기 알람을 멈추게 한다.
        Android 는 data message 로 받아 앱이 울리던 알림을 걷고 부재중 알림을 띄운다.
        """

        def build(remaining):
            payload = push_send._build_message(token, title=title, body=body, data=data)
            message = payload["message"]
            alert = message.pop("notification")
            message["android"] = {"priority": "high", "ttl": f"{remaining}s"}
            message["webpush"] = {"headers": {"TTL": str(remaining)}, "notification": alert}
            aps = message["apns"]["payload"]["aps"]
            aps["alert"] = alert
            aps.pop("sound", None)
            aps["content-available"] = 1
            aps["category"] = "MORNING_CALL_MISSED"
            message["apns"]["headers"] = {
                "apns-push-type": "alert",
                "apns-priority": "10",
                "apns-expiration": str(int(expires_at.timestamp())),
                # 울리던 회차 알림을 같은 자리에서 부재중으로 바꾼다.
                "apns-collapse-id": f"morning-call-{data['occurrence_id']}",
            }
            return payload

        return await self._deliver(expires_at, build)

    async def _deliver(self, expires_at, build):
        credentials = push_send._credentials()
        if credentials is None:
            return DeliveryResult(code="FCM_NOT_CONFIGURED")
        remaining = (expires_at - datetime.now(timezone.utc)).total_seconds()
        if remaining <= 0:
            return DeliveryResult(retryable=False, code="EXPIRED")
        # 전체 auth + HTTP 수행을 lease 안에 제한한다. DB connection은 들고 있지 않다.
        budget = min(remaining, self.settings.morning_call_lease_seconds / 2)
        try:
            async with asyncio.timeout(budget):
                creds, project_id = credentials
                async with self._auth_lock:
                    access_token = await push_send._access_token(creds)
                remaining = int(
                    (expires_at - datetime.now(timezone.utc)).total_seconds()
                )
                if remaining <= 0:
                    return DeliveryResult(retryable=False, code="EXPIRED")
                payload = build(remaining)
                if self._client is None:
                    self._client = httpx.AsyncClient(
                        timeout=self.settings.fcm_timeout_seconds
                    )
                response = await self._client.post(
                    push_send.FCM_ENDPOINT.format(project_id=project_id),
                    headers={"Authorization": f"Bearer {access_token}"},
                    json=payload,
                )
                try:
                    result = response.json()
                except ValueError:
                    result = {}
                if not isinstance(result, dict):
                    result = {}
                if response.status_code == 200 and isinstance(result.get("name"), str):
                    return DeliveryResult(
                        accepted=True,
                        retryable=False,
                        code="ACCEPTED",
                        message_id=result["name"],
                    )
                error = result.get("error")
                details = error.get("details", []) if isinstance(error, dict) else []
                if not isinstance(details, list):
                    details = []
                invalid = any(
                    isinstance(item, dict)
                    and item.get("@type")
                    == "type.googleapis.com/google.firebase.fcm.v1.FcmError"
                    and item.get("errorCode") == "UNREGISTERED"
                    for item in details
                )
                if invalid:
                    return DeliveryResult(
                        retryable=False, code="UNREGISTERED", invalid_token=True
                    )
                # 403/404만으로 토큰을 삭제하지 않는다. 인증·project 오류도 같은 HTTP 값이다.
                retryable = (
                    response.status_code in (401, 403, 408, 429)
                    or response.status_code >= 500
                    or response.status_code == 200
                )
                delay = max(
                    60 if response.status_code == 429 else 0,
                    retry_after(response.headers.get("Retry-After")),
                )
                return DeliveryResult(
                    retryable=retryable,
                    code=f"FCM_HTTP_{response.status_code}",
                    retry_after_seconds=delay,
                )
        except (TimeoutError, httpx.HTTPError):
            return DeliveryResult(code="FCM_NETWORK_ERROR")
