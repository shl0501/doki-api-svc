"""모닝콜 도메인의 업무 예외."""

from __future__ import annotations

from app.errors import DomainError


class MorningCallRejected(DomainError):
    """모닝콜 거절. 상태·코드는 자리마다 다르다(기본 409). 응답 `{code}`."""

    detail_form = "object"

    def __init__(self, code: str, status_code: int = 409) -> None:
        self.code = code
        self.status_code = status_code
        super().__init__()
