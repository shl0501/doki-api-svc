"""인증 전에 필요한 공개 운영 설정과 공지.

`app_config` 에는 앱에 내려주면 안 되는 운영 설정도 산다. 공개로 표시된 행
(`is_public`)만 반환한다.
"""

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.session import get_db
from app.models.system.app_config import AppConfig
from app.models.system.notice import Notice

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
    return config
