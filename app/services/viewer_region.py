"""요청을 보낸 사람이 어느 나라(미국이면 어느 주)에서 접속했는가.

CloudFront 가 원본(api-svc)으로 넘기는 두 헤더를 읽는다.

    CloudFront-Viewer-Country          ISO 3166-1 alpha-2 (예: "KR", "US")
    CloudFront-Viewer-Country-Region   ISO 3166-2 하위 코드 (예: "TX")

## 위조 방지 — 원본 비밀 헤더가 맞을 때만 믿는다

ALB 주소가 공개로 열려 있어 위 두 헤더는 누구나 적어 보낼 수 있다. 그대로 믿으면 국내
미성년자가 해외로 위장해 자기 신고만으로 성인 콘텐츠를 연다. 그래서 CloudFront 만 아는
원본 사용자 지정 헤더 `X-Origin-Verify` 가 `CLOUDFRONT_ORIGIN_SECRET` 과 같을 때만 국가·주
헤더를 믿는다. **비밀이 비었거나 다르면, 헤더가 없거나 모양이 틀리면 KR** — 국내 본인인증
규칙(가장 엄격한 쪽)으로 떨어진다(fail closed). DEBUG 에서만 `X-Debug-Country` 로 덮어쓸 수 있다.

판정 자체(비밀 헤더 확인·헤더 정규화)는 결제와 같은 `app/services/payment/region.py` 의
`viewer_location` 하나로 한다 — 결제수단과 성인 게이트가 서로 다른 나라를 보면 안 된다.
이 모듈은 그 결과를 요청 전체에서 읽게 contextvar 로 옮기는 일만 한다.

값은 contextvar 에 담아 요청 처리 전체(서비스 계층 포함)에서 읽는다 — `client_platform`
과 같은 방식이다. 미들웨어가 요청마다 새로 쓰므로 요청 간에 새지 않는다.
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass

from starlette.requests import Request

from app.config import get_settings
from app.services.payment.region import viewer_location

COUNTRY_HEADER = "CloudFront-Viewer-Country"
COUNTRY_REGION_HEADER = "CloudFront-Viewer-Country-Region"
DEBUG_COUNTRY_HEADER = "X-Debug-Country"
#: CloudFront 원본 사용자 지정 헤더. 이 값이 `CLOUDFRONT_ORIGIN_SECRET` 과 같아야 국가 헤더를 믿는다.
ORIGIN_VERIFY_HEADER = "X-Origin-Verify"

DOMESTIC_COUNTRY = "KR"


@dataclass(frozen=True)
class ViewerRegion:
    country: str
    #: 나라 안의 하위 지역(미국이면 주). 모르면 None.
    subdivision: str | None = None

    @property
    def is_domestic(self) -> bool:
        return self.country == DOMESTIC_COUNTRY


_DEFAULT = ViewerRegion(DOMESTIC_COUNTRY)
_viewer_region: ContextVar[ViewerRegion] = ContextVar("viewer_region", default=_DEFAULT)


def _clean_country(raw: str | None) -> str | None:
    value = (raw or "").strip().upper()
    # CloudFront 는 알 수 없는 나라를 "XX" 로 보낸다 — 모르는 것과 같다.
    if len(value) != 2 or not value.isalpha() or value == "XX":
        return None
    return value


def _clean_subdivision(raw: str | None, country: str) -> str | None:
    value = (raw or "").strip().upper()
    # "US-TX" 처럼 나라 접두가 붙어 와도 받는다.
    if value.startswith(f"{country}-"):
        value = value[len(country) + 1 :]
    if not value or len(value) > 3 or not value.isalnum():
        return None
    return value


def parse_viewer_region(country: str | None, subdivision: str | None) -> ViewerRegion:
    cleaned = _clean_country(country)
    if cleaned is None:
        return _DEFAULT
    return ViewerRegion(cleaned, _clean_subdivision(subdivision, cleaned))


def set_viewer_region(country: str | None, subdivision: str | None = None) -> None:
    _viewer_region.set(parse_viewer_region(country, subdivision))


def current_viewer_region() -> ViewerRegion:
    return _viewer_region.get()


class ViewerRegionMiddleware:
    """믿을 수 있는 접속 지역을 contextvar 로 옮기는 순수 ASGI 미들웨어."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http":
            country, subdivision = viewer_location(Request(scope), get_settings())
            set_viewer_region(country, subdivision)
        await self.app(scope, receive, send)
