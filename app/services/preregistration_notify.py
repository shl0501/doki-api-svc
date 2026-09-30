"""사전신청이 들어왔다고 운영자에게 알린다.

알림은 덤이다. 실패해도 신청은 이미 저장됐으므로 신청자에게 오류를 돌려주지 않는다.

연락처는 가려서 보낸다. 채널은 회사 밖의 서비스이고 거기 남은 글은 우리가 지울 수 없다.
전체 연락처는 DB(`app_preregistration`)에서 본다.
"""

from __future__ import annotations

import logging
from urllib.parse import urlsplit

import httpx

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 5.0


def mask_contact(contact: str) -> str:
    """앞 두 글자만 남긴다. 이메일은 @ 앞뒤를 따로 가린다."""

    def keep_head(text: str, visible: int = 2) -> str:
        if len(text) <= visible:
            return text[:1] + "*" * max(len(text) - 1, 1)
        return text[:visible] + "*" * min(len(text) - visible, 6)

    value = contact.strip()
    local, at, domain = value.partition("@")
    if at and local and domain:
        name, dot, rest = domain.partition(".")
        return f"{keep_head(local)}@{keep_head(name)}{dot}{rest}"
    digits = [ch for ch in value if ch.isdigit()]
    if len(digits) >= 8 and len(digits) >= len(value) - 4:
        # 전화번호: 끝 네 자리만 남긴다.
        return "*" * (len(digits) - 4) + "".join(digits[-4:])
    return keep_head(value)


def build_message(*, registration_id: int, contact: str, marketing_agreed: bool, total: int) -> str:
    consent = "동의" if marketing_agreed else "미동의"
    return (
        f"📱 새 앱 사전신청 #{registration_id}\n"
        f"연락처: {mask_contact(contact)}\n"
        f"광고성 정보 수신: {consent}\n"
        f"누적 신청: {total}명"
    )


def _payload(url: str, message: str) -> dict[str, str]:
    host = (urlsplit(url).hostname or "").lower()
    if host.endswith("discord.com") or host.endswith("discordapp.com"):
        return {"content": message}
    if host.endswith("slack.com"):
        return {"text": message}
    # 어느 쪽인지 모르면 둘 다 싣는다. 두 서비스 모두 모르는 키는 무시한다.
    return {"content": message, "text": message}


async def notify_preregistration(
    url: str,
    *,
    registration_id: int,
    contact: str,
    marketing_agreed: bool,
    total: int,
) -> bool:
    """알렸으면 True. 주소가 없거나 실패하면 False — 예외를 밖으로 내지 않는다."""
    target = url.strip()
    if not target:
        return False
    message = build_message(
        registration_id=registration_id,
        contact=contact,
        marketing_agreed=marketing_agreed,
        total=total,
    )
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
            response = await client.post(target, json=_payload(target, message))
        if response.status_code >= 400:
            # 주소에 토큰이 들어 있다. 로그에는 상태만 남긴다.
            logger.warning("preregistration notify failed: status=%s", response.status_code)
            return False
        return True
    except httpx.HTTPError as exc:
        logger.warning("preregistration notify failed: %s", type(exc).__name__)
        return False
