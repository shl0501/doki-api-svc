from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_required_member_id
from app.api.schemas.conversation import CallResponse
from app.api.schemas.morning_call import (
    DeviceAlarmsRequest,
    DeviceAlarmsResponse,
    MorningCallListResponse,
    MorningCallOccurrenceResponse,
    MorningCallRequest,
    MorningCallResponse,
)
from app.db.session import get_db
from app.models.morning_call import MorningCallSchedule
from app.services.morning_call import service
from app.services.morning_call.timing import database_now, utc

router = APIRouter(prefix="/api/v1", tags=["morning-call"])


@router.get("/me/morning-calls", response_model=MorningCallListResponse)
async def list_schedules(
    db: AsyncSession = Depends(get_db), member_id: int = Depends(get_required_member_id)
):
    rows = await db.scalars(
        select(MorningCallSchedule)
        .where(MorningCallSchedule.member_id == member_id)
        .order_by(MorningCallSchedule.id)
    )
    return MorningCallListResponse(
        schedules=[service.schedule_response(row) for row in rows]
    )


@router.put("/me/morning-call-alarms", response_model=DeviceAlarmsResponse)
async def report_device_alarms(
    body: DeviceAlarmsRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """이 기기가 모닝콜을 기기 알람(AlarmKit)으로 울린다고 알린다.

    알린 예약·버전의 회차 푸시는 이 기기에만 소리 없이 간다. 같은 회원의 다른 기기는
    영향을 받지 않는다. 토큰이 이 회원의 등록 기기가 아니면 404 다.
    """
    quiet = await service.set_device_alarms(
        db, member_id=member_id, token=body.token, alarms=body.alarms
    )
    await db.commit()
    return DeviceAlarmsResponse(quiet_schedules=quiet)


@router.put(
    "/characters/{character_id}/morning-call", response_model=MorningCallResponse
)
async def save(
    character_id: int,
    body: MorningCallRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    row = await service.save_schedule(
        db, member_id=member_id, character_id=character_id, body=body
    )
    response = service.schedule_response(row)
    await db.commit()
    return response


@router.delete("/characters/{character_id}/morning-call", status_code=204)
async def disable(
    character_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    await service.disable_schedule(db, member_id=member_id, character_id=character_id)
    await db.commit()


@router.get(
    "/morning-calls/{occurrence_id}", response_model=MorningCallOccurrenceResponse
)
async def detail(
    occurrence_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    schedule, occurrence = await service.owned_occurrence(
        db, occurrence_id=occurrence_id, member_id=member_id
    )
    state = occurrence.status
    if state == "pending" and utc(occurrence.expires_at) <= await database_now(db):
        state = "expired"
    return MorningCallOccurrenceResponse(
        id=occurrence.id,
        character_id=schedule.character_id,
        scheduled_at=utc(occurrence.scheduled_at),
        expires_at=utc(occurrence.expires_at),
        status=state,
        call_id=occurrence.call_id,
        received_at=utc(occurrence.received_at) if occurrence.received_at else None,
        accepted_at=utc(occurrence.accepted_at) if occurrence.accepted_at else None,
    )


@router.post("/morning-calls/{occurrence_id}/accept", response_model=CallResponse)
async def accept(
    occurrence_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    call, resumed = await service.accept(
        db, occurrence_id=occurrence_id, member_id=member_id
    )
    response = CallResponse(
        call_id=call.id,
        status=call.status,
        started_at=call.started_at,
        ended_at=call.ended_at,
        mission_stage=call.mission_stage,
        resumed=resumed,
    )
    await db.commit()
    return response


@router.post("/morning-calls/{occurrence_id}/decline", status_code=204)
async def decline(
    occurrence_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    await service.decline(db, occurrence_id=occurrence_id, member_id=member_id)
    await db.commit()


@router.post("/morning-calls/{occurrence_id}/received", status_code=204)
async def received(
    occurrence_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    await service.received(db, occurrence_id=occurrence_id, member_id=member_id)
    await db.commit()
