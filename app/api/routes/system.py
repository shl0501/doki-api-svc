"""인증 전에 필요한 공개 운영 설정과 공지.

`app_config` 에는 앱에 내려주면 안 되는 운영 설정도 산다. 공개로 표시된 행
(`is_public`)만 반환한다.
"""

import json

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_optional_member_id
from app.config import get_settings
from app.db.session import get_db
from app.models.system.app_config import AppConfig
from app.models.system.notice import Notice
from app.services import app_settings
from app.services.company_info import localized_company_info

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
async def read_public_app_config(
    db: AsyncSession = Depends(get_db),
    member_id: int | None = Depends(get_optional_member_id),
) -> dict[str, str]:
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
        # 앱은 이 문구를 언어에 맞춰 그대로 보인다(옛 앱은 위 한국어 원문을 자기 표로 바꾼다).
        config["company_info.localized"] = json.dumps(
            localized_company_info(config["company_info"]), ensure_ascii=False
        )
    if member_id is not None:
        # 테스터 먼저 보기: 꺼진 스위치도 목록에 든 회원에게는 켜서 준다(`app_settings.TESTER_FLAGS`).
        # 응답은 no-store 라 다른 사람에게 캐시되지 않는다. 목록 값이 틀려도 설정 전체를 막지 않는다.
        for key, testers in app_settings.TESTER_FLAGS.items():
            if config.get(key) == "true":
                continue
            try:
                if member_id in await app_settings.get(db, testers):
                    config[key] = "true"
            except (app_settings.AppSettingMissing, app_settings.AppSettingInvalid):
                continue
    return config
