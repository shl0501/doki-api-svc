"""Restartable exact-receipt backfill; never infer dialogue order from history."""
from sqlalchemy import String, cast, select

from app.models import ChatRunFinalization, ChatStreamTurn
from app.models.chatting.chat_run_event_receipt import ChatRunEventReceipt as Receipt
from app.services.conversation import finalization as f


async def backfill_committed_markers(db, run_id, *, limit=100, after_id=None):
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('marker recovery batch must be 1..1000')
    if after_id is not None and (not isinstance(after_id, str) or not 1 <= len(after_id) <= 128):
        raise ValueError('invalid marker recovery cursor')
    run = await db.get(ChatRunFinalization, run_id)
    if run is None:
        return 0, None
    await f.lock_pair(db, run.member_id, run.character_id)
    turn = ChatStreamTurn
    query = select(turn, Receipt.turn_no).join(Receipt, (
        (turn.chat_svc_run_id == Receipt.run_id) & (turn.generation_job_id == Receipt.job_id)
        & (turn.generation_attempt == Receipt.attempt)
        & (cast(turn.terminal_event_id, String) == Receipt.terminal_event_id)
    )).where(turn.chat_svc_run_id == run_id, turn.member_id == run.member_id,
        turn.character_id == run.character_id, turn.status == 'completed',
        turn.committed_turn_no.is_(None), Receipt.state == 'applied', Receipt.turn_no >= 0)
    if after_id is not None:
        query = query.where(turn.id > after_id)
    rows = (await db.execute(query.order_by(turn.id).limit(limit).with_for_update(of=turn))).all()
    for row, number in rows:
        row.committed_turn_no = number
    await db.flush()
    return len(rows), rows[-1][0].id if rows else None
