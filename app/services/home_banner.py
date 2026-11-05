"""홈 배너의 업무 예외. 관리자 배너 등록·수정이 던진다."""

from __future__ import annotations

from app.errors import NotFound, Unprocessable


class BannerNotFound(NotFound):
    """404 `{code}`."""

    code = "BANNER_NOT_FOUND"
    detail_form = "object"


class BannerKoTitleRequired(Unprocessable):
    """422 `{code, message}`."""

    code = "KO_TITLE_REQUIRED"
    detail_form = "object"


class BannerInvalidPeriod(Unprocessable):
    """422 `{code, message}`."""

    code = "INVALID_PERIOD"
    detail_form = "object"
