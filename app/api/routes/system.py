"""인증 전에 필요한 공개 운영 설정.

비밀값을 통째로 직렬화하지 않고 앱에 공개해도 되는 키만 명시적으로 반환한다.
"""

from fastapi import APIRouter

from app.config import get_settings

router = APIRouter(prefix="/api/v1", tags=["system"])


@router.get("/app/config", response_model=dict[str, str])
async def read_public_app_config() -> dict[str, str]:
    settings = get_settings()
    config: dict[str, str] = {}
    if settings.company_info:
        config["company_info"] = settings.company_info
    if settings.legal_support_email.strip():
        config["support_email"] = settings.legal_support_email.strip()
    return config
