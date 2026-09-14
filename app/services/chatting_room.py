"""회원·캐릭터 쌍의 대화방 get-or-create.

방을 만들거나 얻는 경로가 둘이다 — 채팅 턴(`character_chat.service`)과 통화 시작
(`conversation.service`). 두 경로가 각자 조회 후 삽입을 하면, 조회와 삽입 사이에
다른 요청이 먼저 넣었을 때 뒤늦은 쪽이 유니크 위반으로 500 이 된다. 실제로 통화
시작이 `uq_member_character_pair` 위반으로 죽어 앱이 callID 를 못 받은 적이 있다.

그래서 두 경로가 같은 구현을 쓰도록 여기에 모은다. 세이브포인트(`begin_nested`)
안에서 넣고, 부딪히면 남이 넣은 행을 다시 읽는다. 어느 쪽이 이기든 결과는 같아야
하는 자리다. 조회·삽입을 감싸는 자문 잠금(`finalization.lock_pair`)에 기대지 않는다 —
그 락을 잡지 않고 이 함수를 부르는 경로가 있어도 방은 하나여야 하기 때문이다.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chatting.chatting_room import ChattingRoom
from app.models.member.member_character import MemberCharacter


async def room_for(
    db: AsyncSession, *, member_id: int, character_id: int
) -> ChattingRoom | None:
    return await db.scalar(
        select(ChattingRoom).where(
            ChattingRoom.member_id == member_id,
            ChattingRoom.character_id == character_id,
        )
    )


async def _pair_for(
    db: AsyncSession, *, member_id: int, character_id: int
) -> MemberCharacter | None:
    return await db.scalar(
        select(MemberCharacter).where(
            MemberCharacter.member_id == member_id,
            MemberCharacter.character_id == character_id,
        )
    )


async def get_or_create_member_character(
    db: AsyncSession, *, member_id: int, character_id: int
) -> MemberCharacter:
    """회원·캐릭터 관계 행을 얻는다. 없으면 넣되, 경합은 재조회로 흡수한다."""
    pair = await _pair_for(db, member_id=member_id, character_id=character_id)
    if pair is not None:
        return pair
    try:
        async with db.begin_nested():
            pair = MemberCharacter(member_id=member_id, character_id=character_id)
            db.add(pair)
            await db.flush()
    except IntegrityError:
        pair = await _pair_for(db, member_id=member_id, character_id=character_id)
        if pair is None:
            raise
    return pair


async def get_or_create_room(
    db: AsyncSession, *, member_id: int, character_id: int
) -> ChattingRoom:
    """회원·캐릭터 쌍의 방을 얻는다. 두 생성 경로가 공유하는 단일 구현이다."""
    room = await room_for(db, member_id=member_id, character_id=character_id)
    if room is not None:
        return room
    pair = await get_or_create_member_character(
        db, member_id=member_id, character_id=character_id
    )
    room = ChattingRoom(
        member_character_id=pair.id,
        member_id=member_id,
        character_id=character_id,
    )
    try:
        async with db.begin_nested():
            db.add(room)
            await db.flush()
    except IntegrityError:
        # 남이 먼저 같은 (member_id, character_id) 방을 넣었다. 그 행을 읽는다.
        room = await room_for(db, member_id=member_id, character_id=character_id)
        if room is None:
            raise
    return room
