import asyncio, json
from sqlalchemy import select
from app.db.session import AsyncSessionLocal
from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_room import ChattingRoom
from app.services.character import clip as clip_service, clip_taxonomy
from app.services.character.clip_picker import _build_system_prompt

CHARS = [(2, 3), (4, 1), (5, 2), (6, 1), (8, 3), (3, 1)]
PER_CHAR = 6

async def pool_for(db, cid, stage):
    data = await clip_service.call_clips(db, cid, stage=stage)
    pool, seen = [], set()
    for c in [*data["reaction"], *data["followup"], *data["action"]]:
        k = c["clip_key"]
        if k in seen or clip_taxonomy.mode(k) != "emotion":
            continue
        seen.add(k)
        pool.append({**c, "use_when": clip_taxonomy.use_when(k)})
    return pool

async def main():
    cases = []
    async with AsyncSessionLocal() as db:
        for cid, stage in CHARS:
            pool = await pool_for(db, cid, stage)
            if len(pool) < 5:
                continue
            prompt = _build_system_prompt("followup", pool, allow_none=True)
            keys = [str(c["clip_key"]) for c in pool]

            rooms = (await db.execute(
                select(ChattingRoom.id).where(ChattingRoom.character_id == cid)
            )).scalars().all()
            if not rooms:
                continue
            rows = (await db.execute(
                select(ChattingHistory)
                .where(ChattingHistory.chatting_room_id.in_(rooms),
                       ChattingHistory.sender_type.in_(("user", "character")),
                       ChattingHistory.content.is_not(None))
                .order_by(ChattingHistory.created_at.asc())
            )).scalars().all()

            # 캐릭터 발화 지점마다 하나. 앞 10줄을 맥락으로 붙인다(운영과 같은 모양).
            spots = [i for i, h in enumerate(rows)
                     if h.sender_type == "character" and len((h.content or "").strip()) > 8]
            step = max(1, len(spots) // PER_CHAR)
            for i in spots[::step][:PER_CHAR]:
                prev = rows[max(0, i - 10):i]
                lines = [("유저: " if h.sender_type == "user" else "캐릭터: ") + h.content.strip()
                         for h in prev]
                lines.append("캐릭터가 방금 한 말: " + rows[i].content.strip())
                cases.append({
                    "id": f"c{cid}s{stage}_{i}",
                    "character_id": cid, "stage": stage,
                    "reply": rows[i].content.strip(),
                    "context": "\n".join(lines),
                    "prompt": prompt, "keys": keys,
                })
    print("@@" + json.dumps(cases, ensure_ascii=False))

asyncio.run(main())
