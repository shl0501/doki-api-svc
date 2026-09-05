"""캐릭터가 지금 내보낼 준비가 됐는가.

통화는 `character.call_enabled`, 채팅은 `character.chat_enabled` 하나만 본다.
자동 판정(영상이 있으면 켠다 / 챕터 행이 있으면 켠다)이 아닌 이유는 **"자산이 있다"와
"내보낼 준비가 됐다"가 다르기 때문이다** — 유이는 1단계 세트가 온전한데도 대화 콘텐츠가
없어 관계가 오르지 않으므로 막아야 한다.

채팅에도 같은 이유가 그대로 적용된다(ADR-0017). 이전 판정 `is_chat_ready` 는 우리가 가진
`character_chapter` 사본의 **모양**(1~3번 CHAPTER + 4번 FREE_CHAT 편성, `synced_at` 도장)을
검사했는데, 그 사본에 쓰는 프로덕션 경로가 없다 — 도장을 찍던 sync 는 이 서비스를 떠났다.
편성을 봐야 한다면 그것은 런타임 게이트가 아니라 발행·테스트의 영역이다.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Character


async def call_allowed(db: AsyncSession, character_id: int) -> bool:
    """이 캐릭터로 통화를 열어도 되는가. 없는 캐릭터도 False."""
    enabled = await db.scalar(
        select(Character.call_enabled).where(Character.id == character_id)
    )
    return bool(enabled)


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
