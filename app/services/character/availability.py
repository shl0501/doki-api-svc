"""캐릭터가 지금 내보낼 준비가 됐는가.

앱 통화는 `character.call_enabled`를 본다. 웹은 대화 생성이 활성화된 캐릭터도
통화를 열 수 있다. 대화 생성 자체가 꺼진 캐릭터를 버튼만 열어 빈 통화로 보내지 않는다.
자동 판정(영상이 있으면 켠다 / 챕터 행이 있으면 켠다)이 아닌 이유는 **"자산이 있다"와
"내보낼 준비가 됐다"가 다르기 때문이다** — 유이는 1단계 세트가 온전한데도 대화 콘텐츠가
없어 관계가 오르지 않으므로 막아야 한다.

채팅에도 같은 이유가 그대로 적용된다(ADR-0017). 이전 판정 `is_chat_ready` 는 우리가 가진
`character_stage` 사본의 **모양**(정해진 개수의 게이트 챕터 + 자유 통화 편성, `synced_at`
도장)을 검사했는데, 그 사본에 쓰는 프로덕션 경로가 없다 — 도장을 찍던 sync 는 이 서비스를
떠났다. 편성을 봐야 한다면 그것은 런타임 게이트가 아니라 발행·테스트의 영역이다.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Character
from app.services import app_settings
from app.services.client_platform import client_is_android, client_is_web
from app.services.viewer import Viewer


async def client_lists_all_characters(
    db: AsyncSession, *, viewer: Viewer | None = None
) -> bool:
    """웹 규칙(모든 캐릭터 노출·통화 완화)을 따르는 요청인가 — 웹, 또는 스위치가 켜진 안드로이드.

    `android.all_characters_enabled`(2026-10-21, 마이그레이션 149)가 안드로이드를 웹과 같게 둔다.
    행이 없거나 틀리면 꺼짐(앱 규칙). iOS·헤더 없음은 늘 앱 규칙이다.
    `viewer` 를 주지 않으면 지금 요청의 플랫폼을 쓴다(`app.services.viewer`).
    """
    is_web = client_is_web() if viewer is None else viewer.is_web
    if is_web:
        return True
    is_android = client_is_android() if viewer is None else viewer.is_android
    if not is_android:
        return False
    try:
        return await app_settings.get(db, app_settings.ANDROID_ALL_CHARACTERS_ENABLED)
    except app_settings.AppSettingError:
        return False


def call_enabled_for_client(character: Character, *, web_rules: bool | None = None) -> bool:
    """웹 규칙에서는 대화 생성이 가능한 캐릭터의 통화 플래그를 완화한다.

    `web_rules` 는 `client_lists_all_characters` 값이다. 주지 않으면 웹 여부만 본다(옛 호출).
    """
    relaxed = client_is_web() if web_rules is None else web_rules
    return bool(character.call_enabled or (relaxed and character.chat_enabled))


async def call_allowed(
    db: AsyncSession, character_id: int, *, viewer: Viewer | None = None
) -> bool:
    """이 캐릭터로 통화를 열어도 되는가. 없는 캐릭터도 False.

    일반 통화 시작과 모닝콜(예약·울림·받기)이 같이 쓰는 규칙이다.
    """
    character = await db.get(Character, character_id)
    if character is None:
        return False
    return call_enabled_for_client(
        character, web_rules=await client_lists_all_characters(db, viewer=viewer)
    )


async def chat_allowed(db: AsyncSession, character_id: int) -> bool:
    """이 캐릭터로 채팅을 열어도 되는가. 없는 캐릭터도 False.

    True 면 대사 생성과 관계 판정을 전부 chat-svc 가 한다. 로컬 폴백은 없다 — 위임
    실패를 로컬 응답으로 숨기면 사용자는 정상 대화로 오인하고 두 저장소의 여정은 더
    벌어진다(ADR-0017).
    """
    enabled = await db.scalar(
        select(Character.chat_enabled).where(Character.id == character_id)
    )
    return bool(enabled)
