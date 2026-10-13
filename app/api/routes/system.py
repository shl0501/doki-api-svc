"""인증 전에 필요한 공개 운영 설정과 공지.

`app_config` 에는 앱에 내려주면 안 되는 운영 설정도 산다. 공개로 표시된 행
(`is_public`)만 반환한다.
"""

import json

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.session import get_db
from app.models.system.app_config import AppConfig
from app.models.system.notice import Notice

from app.services.character.action_category import (
    PRIVATE_ACTION_CATEGORY,
    resolve_action_category,
)
from app.services.client_platform import client_gets_special_actions

router = APIRouter(prefix="/api/v1", tags=["system"])


class NoticeItem(BaseModel):
    id: int
    title: str
    body: str
    is_pinned: bool
    created_at: str


class NoticeListResponse(BaseModel):
    notices: list[NoticeItem]


@router.get("/notices", response_model=NoticeListResponse)
async def list_notices(db: AsyncSession = Depends(get_db)) -> NoticeListResponse:
    """게시된 공지. 고정이 먼저, 그다음 최신순.

    앱에 문구를 박아 두면 공지 한 줄 고치는 데 심사를 다시 받아야 한다. 행을
    넣으면 바로 뜨도록 DB 에 둔다. `published` 가 있어 초안으로 미리 넣어 두고
    때가 되면 켤 수 있다.
    """
    rows = (
        await db.scalars(
            select(Notice)
            .where(Notice.published.is_(True))
            .order_by(Notice.is_pinned.desc(), Notice.id.desc())
            .limit(50)
        )
    ).all()
    return NoticeListResponse(
        notices=[
            NoticeItem(
                id=n.id,
                title=n.title,
                body=n.body,
                is_pinned=n.is_pinned,
                created_at=n.created_at.date().isoformat(),
            )
            for n in rows
        ]
    )


@router.get("/app/config", response_model=dict[str, str])
async def read_public_app_config(db: AsyncSession = Depends(get_db)) -> dict[str, str]:
    """앱에 내려주는 운영 설정.

    두 곳에서 온다. 사업자 정보·고객센터 메일처럼 배포와 함께 정해지는 값은
    settings 가 갖고, 그 밖의 값은 `app_config` 표의 공개 행에서 온다 — 앱을 다시
    심지 않고 바꾸려고 표를 둔 것이므로 **표가 설정을 이긴다.**
    """
    config: dict[str, str] = {}
    settings = get_settings()
    if settings.company_info:
        config["company_info"] = settings.company_info
    if settings.legal_support_email.strip():
        config["support_email"] = settings.legal_support_email.strip()
    rows = (
        await db.execute(
            select(AppConfig.key, AppConfig.value).where(AppConfig.is_public.is_(True))
        )
    ).all()
    config.update({key: value for key, value in rows})
    if "company_info" in config:
        config["company_info"] = settings.redact_business_address(config["company_info"])
    if "action.categories" in config and not client_gets_special_actions():
        config["action.categories"] = _app_action_categories(config["action.categories"])
    return config


def _app_action_categories(raw: str) -> str:
    """iOS 용 특별행동 탭 목록 — 스페셜(`private`) 탭을 뺀다. 웹·안드로이드는 원문 그대로.

    iOS 에는 `private` 분류 행동을 아예 보내지 않는다
    (`special_action_hidden_from_client`). 탭만 남으면 늘 빈 "준비 중" 탭인데, 이름·아이콘(하트)만으로도 심사에서 성인 콘텐츠의 흔적으로
    읽힌다. 웹은 손대지 않는다. 값이 이상하면 원문을 그대로 돌려준다 — 앱이 기본 탭으로
    떨어진다.
    """
    try:
        categories = json.loads(raw)
    except (TypeError, ValueError):
        return raw
    if not isinstance(categories, list):
        return raw
    kept = [
        item
        for item in categories
        if not (
            isinstance(item, dict)
            and resolve_action_category(str(item.get("id") or ""))
            == PRIVATE_ACTION_CATEGORY
        )
    ]
    if len(kept) == len(categories) or not kept:
        return raw
    return json.dumps(kept, ensure_ascii=False)
