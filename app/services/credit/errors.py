"""크레딧 라우트(출석·피드백·특가)의 업무 예외."""

from __future__ import annotations

from app.errors import Forbidden, NotFound


class GuestNotAllowed(Forbidden):
    """게스트는 출석·피드백을 쓸 수 없다. 403 `{code}`."""

    code = "GUEST_NOT_ALLOWED"
    detail_form = "object"


class OfferNotFound(NotFound):
    """모르는 특가 코드다. 404, 옛 detail 은 문장."""

    code = "OFFER_NOT_FOUND"
    default_message = "특가를 찾을 수 없습니다."
