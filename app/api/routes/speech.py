"""통화 받아쓰기 창구.

앱이 마이크로 녹음한 것을 올리면 글로 바꿔 돌려준다. 녹음은 저장하지 않는다 —
전사에 쓰고 버린다.

## 왜 통화에 묶는가

호출 하나가 곧 OpenAI 과금이다. 그래서 "로그인했는가"만 보면 부족하다 —
`/api/v1/auth/guest` 는 아무 검증 없이 토큰을 내주므로, 로그인 게이트는 요청
한 번이면 넘어간다. 실제로 막으려던 시나리오가 그대로 열려 있었다.

그래서 **살아 있는 본인 통화**를 함께 요구한다. 이러면 두 가지가 한 번에 풀린다.

    비용    통화를 열지 않으면 전사를 부를 수 없다
    게스트  게스트는 통화를 몇 번밖에 못 여니(`guest.call_limit`) 그 안에서만 쓴다

게스트 한도를 여기서 다시 세지 않는다. 통화에 묶으면 저절로 따라오고, 두 곳에서
세면 언젠가 두 숫자가 갈린다.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_required_member_id
from app.db.session import get_db
from app.services.conversation.service import active_call_for
from app.services.speech.transcribe import (
    MAX_AUDIO_BYTES,
    TranscriptionUnavailable,
    normalize_language,
    transcribe,
)

router = APIRouter(prefix="/api/v1", tags=["speech"])


@router.post("/speech/transcribe")
async def transcribe_speech(
    audio: Annotated[UploadFile, File()],
    call_id: Annotated[int, Form()],
    language: Annotated[str, Form()] = "auto",
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
) -> dict[str, str]:
    """녹음 한 편을 글로 바꾼다.

    `call_id` 는 앱이 이미 갖고 있는 값이다 — `/calls/{call_id}/end` 에 쓰는 그것과
    같다. 끝난 통화나 남의 통화를 대면 403 이다.

    아무 말도 없이 눌렀다 뗀 경우 빈 문자열을 돌려준다. 오류가 아니므로 앱은
    입력창을 그대로 두면 된다.
    """
    if await active_call_for(db, member_id=member_id, call_id=call_id) is None:
        # 끝난 통화·남의 통화·없는 통화를 하나로 묶어 답한다. 무엇이 틀렸는지
        # 알려 주면 남의 통화 id 를 찾는 데 쓸 수 있다.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "CALL_NOT_ACTIVE"},
        )

    data = await audio.read()
    if not data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="녹음이 비어 있습니다."
        )
    if len(data) > MAX_AUDIO_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="녹음이 너무 깁니다. 짧게 나눠서 말해 주세요.",
        )

    try:
        # 먼저 검증해 잘못된 값은 공급사 호출 전에 거절한다.
        normalize_language(language)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(error),
        ) from None

    try:
        text = await transcribe(
            data,
            filename=audio.filename or "speech.m4a",
            language=language,
        )
    except TranscriptionUnavailable:
        # 사유를 그대로 내려보내지 않는다 — 키 부재나 공급사 오류가 그대로 앱에
        # 뜰 이유가 없다. 앱은 자판으로 떨어지면 된다.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="지금은 음성 인식을 쓸 수 없어요. 자판으로 입력해 주세요.",
        ) from None

    return {"text": text}
