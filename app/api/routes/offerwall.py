"""오퍼월(무료 충전소) — 띄울 공급자 목록과 서버 간 포스트백. 서비스는 `services.credit.offerwall`.

포스트백은 회원 토큰이 없는 콜백이다. 공급자 확인·허용 IP·서명은 의존성
`verified_offerwall_postback` 하나가 먼저 하고(ADR-0035 X8 `CALLBACK_GUARDS`), 통과하지 못한
요청은 행을 남기지 않는다. 네트워크가 GET 으로 보내는 경우가 많아 GET·POST 를 모두 받는다 —
GET 이 쓰는 유일한 자리다.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import APIRouter, Depends, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_required_member_id
from app.api.schemas.offerwall import OfferwallProviderItem
from app.config import Settings, get_settings
from app.db.session import get_db
from app.services import app_settings
from app.services.credit import offerwall
from app.services.member import guest_limits

router = APIRouter(prefix="/api/v1", tags=["offerwall"])


@dataclass(frozen=True)
class VerifiedPostback:
    provider: offerwall.OfferwallProvider
    params: dict[str, str]


async def _params(request: Request) -> dict[str, str]:
    """쿼리와 본문(폼·JSON)을 합친다. 같은 이름이면 본문이 이긴다. 값은 받은 문자열 그대로."""
    params = dict(request.query_params)
    if request.method == "POST":
        body = await request.body()
        params.update(offerwall.body_params(request.headers.get("content-type", ""), body))
    return params


async def verified_offerwall_postback(
    provider: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> VerifiedPostback:
    """공급자가 켜져 있는지(404), 허용 IP 인지(403), 서명이 맞는지(403) 본다.

    설정 행을 못 읽거나 시크릿이 없으면 5xx — 고치면 네트워크의 재전송이 지급된다.
    """
    providers = await app_settings.read_in_transaction(db, app_settings.OFFERWALL_PROVIDERS)
    config = offerwall.enabled_provider(providers, provider)
    secret = offerwall.provider_secret(settings, config.key)
    if not secret:
        raise offerwall.OfferwallNotConfigured()
    offerwall.check_ip(config, request.client.host if request.client else None)
    params = await _params(request)
    offerwall.check_signature(config, params, secret)
    return VerifiedPostback(config, params)


@router.api_route(
    "/offerwall/{provider}/postback",
    methods=["GET", "POST"],
    response_class=PlainTextResponse,
)
async def offerwall_postback(
    postback: VerifiedPostback = Depends(verified_offerwall_postback),
    db: AsyncSession = Depends(get_db),
):
    """오퍼월 네트워크의 서버 간 포스트백. 지급하면 `ok_body`, 이미 지급한 거래면 `dup_body`(200).

    모르는 회원·보상 범위 밖은 400 이고 「처리 못 한 알림」 행이 남는다(서비스 머리말).
    """
    result = await offerwall.accept_postback(db, postback.provider, postback.params)
    return PlainTextResponse(result.body)


@router.get("/offerwall/providers", response_model=list[OfferwallProviderItem])
async def offerwall_providers(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """이 회원에게 띄울 오퍼월. 꺼졌거나 `title`·`launch_url` 이 없는 공급자는 빠진다.
    게스트와 설정을 못 읽을 때는 빈 목록이다(기본 `{}` 도 빈 목록)."""
    if await guest_limits.is_guest(db, member_id):
        return []
    try:
        providers = await app_settings.get(db, app_settings.OFFERWALL_PROVIDERS)
    except app_settings.AppSettingError:
        return []
    items = []
    for key, config in providers.items():
        url = offerwall.launch_url_for(config, member_id) if config.enabled else None
        if url is not None:
            items.append(OfferwallProviderItem(provider=key, title=config.title, url=url))
    return items
