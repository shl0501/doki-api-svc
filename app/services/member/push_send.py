"""FCM 푸시 발송.

토큰을 모아 두는 곳은 `push_token`, 실제로 보내는 곳이 여기다.

키 파일이 없으면 발송기는 통째로 꺼진다 — 토큰 등록은 그대로 되고 보내기만
건너뛴다. 로컬·CI 에서 키 없이 돌려도 아무것도 깨지지 않아야 하기 때문이다.

FCM HTTP v1 을 직접 부른다. `firebase-admin` SDK 를 쓰지 않는 이유는 둘이다 —
그쪽은 동기 HTTP 라 이 앱의 async 경로에서 스레드로 감싸야 하고, grpc 를 포함해
의존성이 크게 늘어난다. 여기서 쓰는 건 액세스 토큰 발급과 POST 하나뿐이다.
"""

from __future__ import annotations

import asyncio
import json
import logging
from functools import lru_cache
from pathlib import Path

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.services.member import push_token

logger = logging.getLogger(__name__)

FCM_SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
FCM_ENDPOINT = "https://fcm.googleapis.com/v1/projects/{project_id}/messages:send"

# 이 토큰으로는 다시 보내도 소용없다는 응답들. 받는 즉시 행을 지운다 —
# 재설치·기기 초기화로 죽은 토큰이 쌓이면 발송 때마다 헛수고가 늘어난다.
_DEAD_TOKEN_STATUSES = frozenset({400, 403, 404})


@lru_cache
def _credentials() -> tuple[object, str] | None:
    """서비스 계정 자격증명과 project_id. 키 파일이 없으면 None(=발송 비활성)."""
    path = get_settings().fcm_credentials_file.strip()
    if not path:
        return None

    file = Path(path)
    if not file.is_file():
        logger.warning("[push] FCM 키 파일이 없다: %s — 발송 비활성", path)
        return None

    # import 를 함수 안에 두는 이유: 키를 안 쓰는 배포에서는 google-auth 가
    # 아예 로드되지 않는다. 임포트 시점에 죽는 일도 없다.
    from google.oauth2 import service_account

    project_id = json.loads(file.read_text()).get("project_id", "")
    if not project_id:
        logger.warning("[push] FCM 키 파일에 project_id 가 없다: %s", path)
        return None

    creds = service_account.Credentials.from_service_account_file(
        str(file), scopes=[FCM_SCOPE]
    )
    return creds, project_id


def _refresh_sync(creds) -> str:
    """google-auth 는 동기다. 호출부에서 스레드로 감싼다."""
    from google.auth.transport.requests import Request

    if not creds.valid:
        creds.refresh(Request())
    return creds.token


async def _access_token(creds) -> str:
    return await asyncio.to_thread(_refresh_sync, creds)


def _build_message(
    token: str, *, title: str, body: str, data: dict[str, str] | None
) -> dict:
    message: dict = {
        "token": token,
        "notification": {"title": title, "body": body},
        # 소리가 없으면 잠금화면에서 조용히 지나간다 — 모닝콜은 그러면 안 된다.
        "apns": {"payload": {"aps": {"sound": "default"}}},
    }
    if data:
        # FCM data 는 값이 전부 문자열이어야 한다. 숫자를 그대로 넣으면 400 이다.
        message["data"] = {k: str(v) for k, v in data.items()}
    return {"message": message}


async def send_to_member(
    db: AsyncSession,
    member_id: int,
    *,
    title: str,
    body: str,
    data: dict[str, str] | None = None,
) -> int:
    """이 회원의 기기 전부에 푸시를 보낸다. 실제로 접수된 기기 수를 돌려준다.

    한 기기가 실패해도 나머지는 계속 보낸다 — 죽은 토큰 하나 때문에 알림
    전체가 안 가면 안 된다. 죽은 토큰은 그 자리에서 지운다.
    """
    tokens = await push_token.tokens_for(db, member_id)
    if not tokens:
        return 0
    return await send_to_tokens(db, tokens, title=title, body=body, data=data)


async def send_to_tokens(
    db: AsyncSession | None,
    tokens: list[str],
    *,
    title: str,
    body: str,
    data: dict[str, str] | None = None,
) -> int:
    """토큰 목록으로 직접 보낸다. `db` 를 주면 죽은 토큰을 지운다."""
    loaded = _credentials()
    if loaded is None:
        logger.info("[push] FCM 키 없음 — 발송 건너뜀 (%d개 기기)", len(tokens))
        return 0
    creds, project_id = loaded

    settings = get_settings()
    access_token = await _access_token(creds)
    url = FCM_ENDPOINT.format(project_id=project_id)
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json; charset=UTF-8",
    }

    dead: list[str] = []
    delivered = 0
    async with httpx.AsyncClient(timeout=settings.fcm_timeout_seconds) as client:
        results = await asyncio.gather(
            *(
                client.post(
                    url, headers=headers, json=_build_message(t, title=title, body=body, data=data)
                )
                for t in tokens
            ),
            return_exceptions=True,
        )

    for token, result in zip(tokens, results, strict=True):
        if isinstance(result, BaseException):
            logger.warning("[push] 발송 실패(네트워크) %s: %s", token[:12], result)
            continue
        if result.status_code == 200:
            delivered += 1
            continue
        if result.status_code in _DEAD_TOKEN_STATUSES:
            logger.info("[push] 죽은 토큰 제거 %s (%d)", token[:12], result.status_code)
            dead.append(token)
            continue
        logger.warning("[push] 발송 실패 %s (%d): %s", token[:12], result.status_code, result.text)

    if dead and db is not None:
        await push_token.drop_tokens(db, dead)

    return delivered
