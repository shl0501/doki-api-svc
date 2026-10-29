"""보는 쪽 — 판정(성인 접근·통화 허용)이 받는 사람에 대해 보는 사실 둘.

플랫폼(web·android·ios·모름)과 접속 국가다. 요청에서는 미들웨어가 헤더로 채운 값을
쓰고(`current_viewer`), 요청 밖(모닝콜 워커)에서는 저장된 사실로 만든다(`device_viewer`).

판정 함수는 이 값을 `viewer` 인자로 받는다. 주지 않으면 지금 요청의 값을 쓴다. 요청 밖에서
인자 없이 부르면 기본값(플랫폼 모름·KR)으로 판정되므로, 워커는 늘 넘겨야 한다.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.services.client_platform import (
    PLATFORM_ANDROID,
    PLATFORM_WEB,
    current_client_platform,
    normalize_platform,
)
from app.services.viewer_region import (
    ViewerRegion,
    current_viewer_region,
    parse_viewer_region,
)


@dataclass(frozen=True)
class Viewer:
    platform: str
    region: ViewerRegion

    @property
    def is_web(self) -> bool:
        return self.platform == PLATFORM_WEB

    @property
    def is_android(self) -> bool:
        return self.platform == PLATFORM_ANDROID


def current_viewer() -> Viewer:
    """지금 요청의 보는 쪽."""
    return Viewer(current_client_platform(), current_viewer_region())


def device_viewer(device_type: str | None, member) -> Viewer:
    """요청 밖에서 기기 하나로 보낼 때의 보는 쪽.

    플랫폼은 기기 단위다 — 앱이 푸시 토큰을 등록할 때 보낸 `member_device.device_type`.
    국가는 계정 단위다 — 그 계정이 성인 확인을 받은 나라(해외 자기 신고면 신고한 나라, 아니면
    본인인증의 국내). 지금 있는 나라는 요청 밖에서 알 수 없다. 받을 때는 앱 요청이라 그때의
    실제 국가로 다시 판정한다.
    """
    country = getattr(member, "adult_self_declared_country", None)
    subdivision = getattr(member, "adult_self_declared_region", None)
    return Viewer(normalize_platform(device_type), parse_viewer_region(country, subdivision))
