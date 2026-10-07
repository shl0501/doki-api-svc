"""이 요청을 보낸 사람이 크레딧을 내는가 — 해외 접속자 무료 판정.

초반 마케팅을 위해 해외(KR 아님) 접속자는 크레딧이 드는 모든 것을 무료로 쓴다.
한국(KR)은 그대로 유료다. 스위치는 `app_config.pricing.overseas_free`(마이그레이션 121).

## 무료가 되는 것은 크레딧·가격뿐이다

관계 조건(여자친구 단계)·성인 게이트(국내 본인인증 / 해외 자기 신고)는 그대로 본다.

## 기록을 남기지 않는다

무료로 연 콘텐츠는 구매 기록·영구 소장 기록·해금 기록을 남기지 않는다. 읽는 쪽에서
"권한 있음"으로 볼 뿐이다. 그래서 스위치를 끄면(또는 한국에서 접속하면) 다시 잠긴다.

## 접속 국가

미들웨어가 채운 `current_viewer_region()` 을 쓴다. CloudFront 비밀 헤더가 맞을 때만
해외로 보고, 아니면 KR 이다(`services.viewer_region`) — 국가 헤더 위조로는 무료가 되지 않는다.
VPN 으로 해외에서 접속한 것처럼 보이면 무료가 된다(CloudFront 가 보는 나라를 믿는다).

## 웹은 이 스위치를 타지 않는다

웹(`X-Client-Platform: web`)은 기능별 무료 규칙(`services.web_free`)으로 따로 간다 — 숏츠·
"너에게만"·private 특별행동은 해외에서도 유료이고, 사진·나머지 특별행동은 국내에서도
무료다. 그래서 웹이면 이 판정은 언제나 "낸다"이고, 스위치는 앱의 해외 무료로만 남는다.
"""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from app.services import app_settings
from app.services.client_platform import client_is_web
from app.services.viewer_region import current_viewer_region

logger = logging.getLogger(__name__)


async def overseas_free_enabled(db: AsyncSession) -> bool:
    """스위치 값. 행이 없거나 값이 틀리면 유료(false)로 본다 — 코드가 공짜를 정하지 않는다."""
    try:
        return await app_settings.get(db, app_settings.PRICING_OVERSEAS_FREE)
    except app_settings.AppSettingError:
        logger.warning("pricing.overseas_free is unavailable; treating viewers as paying")
        return False


async def viewer_pays_nothing(db: AsyncSession) -> bool:
    """이 요청의 사람은 크레딧 없이 쓰는가. 앱 && 해외 접속 && 스위치 켜짐."""
    if client_is_web() or current_viewer_region().is_domestic:
        return False
    return await overseas_free_enabled(db)
