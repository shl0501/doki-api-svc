"""쇼츠 도메인의 업무 예외."""

from __future__ import annotations

from app.errors import NotFound, Unprocessable


class ShortsNotFound(NotFound):
    """앱 라우트의 문장은 「쇼츠」, 관리자 라우트는 「숏츠」 — 옛 detail 을 그대로 두려고
    관리자 쪽은 문장을 넘긴다."""

    code = "SHORTS_NOT_FOUND"
    default_message = "쇼츠를 찾을 수 없습니다."


class ShortsPriceRequired(Unprocessable):
    """유료로 돌리는데 가격을 정할 곳이 없다. 422 `{code, message}`."""

    code = "PRICE_REQUIRED"
    detail_form = "object"
