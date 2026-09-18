import json
import uuid
from collections.abc import AsyncIterable, AsyncIterator
from dataclasses import replace

from app.services.chat_stream.types import (
    GenerationExecutionMode,
    NormalizedStreamFrame,
    OpeningSource,
    ParsedSSEFrame,
    RelayContractState,
    StreamOperationKind,
    UpstreamProtocolError,
)


MAX_SSE_EVENT_ID = 2**63 - 1
_DURABLE_EVENTS = frozenset(
    {
        "accepted",
        "sentence",
        "output_ready",
        "failed",
        "audio",
        "video",
        "assessment_ready",
    }
)
_EPHEMERAL_EVENTS = frozenset({"draft_delta", "draft_reset"})
_PUBLIC_EVENTS = _DURABLE_EVENTS | _EPHEMERAL_EVENTS


class SSEDecoder:
    """Decode delimiter-terminated SSE frames without losing their raw bytes."""

    def __init__(self, max_frame_bytes: int):
        if max_frame_bytes <= 0:
            raise ValueError("max_frame_bytes must be greater than zero")
        self._max_frame_bytes = max_frame_bytes
        self._buffer = bytearray()

    def feed(self, chunk: bytes) -> tuple[ParsedSSEFrame, ...]:
        self._buffer.extend(chunk)
        frames: list[ParsedSSEFrame] = []

        while True:
            delimiter_start, delimiter_size = self._find_delimiter()
            if delimiter_start is None:
                self._check_size()
                break

            frame_size = delimiter_start + delimiter_size
            if frame_size > self._max_frame_bytes:
                raise ValueError("SSE frame exceeds max_frame_bytes")

            raw = bytes(self._buffer[:frame_size])
            del self._buffer[:frame_size]
            frame = self._parse_frame(raw, delimiter_size)
            if frame is not None:
                frames.append(frame)

        return tuple(frames)

    def finish(self) -> tuple[ParsedSSEFrame, ...]:
        """Discard an unterminated frame, as SSE dispatches only at a blank line."""
        self._buffer.clear()
        return ()

    def finalize(self) -> tuple[ParsedSSEFrame, ...]:
        return self.finish()

    def _find_delimiter(self) -> tuple[int | None, int]:
        candidates = (
            (self._buffer.find(b"\n\n"), 2),
            (self._buffer.find(b"\r\n\r\n"), 4),
        )
        present = [(index, size) for index, size in candidates if index >= 0]
        if not present:
            return None, 0
        return min(present)

    def _check_size(self) -> None:
        if len(self._buffer) > self._max_frame_bytes:
            raise ValueError("SSE frame exceeds max_frame_bytes")

    def _parse_frame(self, raw: bytes, delimiter_size: int) -> ParsedSSEFrame | None:
        payload = raw[:-delimiter_size]
        try:
            text = payload.decode("utf-8")
        except UnicodeDecodeError:
            return ParsedSSEFrame(raw=raw, event=None, event_id=None, data=None)

        event: str | None = None
        event_id: int | None = None
        event_id_valid = True
        data_lines: list[str] = []
        recognized_field = False
        comment = False

        for line in text.replace("\r\n", "\n").split("\n"):
            if not line or line.startswith(":"):
                comment = comment or line.startswith(":")
                continue
            if ":" in line:
                field, value = line.split(":", 1)
                if value.startswith(" "):
                    value = value[1:]
            else:
                field, value = line, ""

            if field == "event":
                event = value
                recognized_field = True
            elif field == "id":
                recognized_field = True
                if not value:
                    # SSE uses an empty id field to reset the client cursor.
                    event_id = None
                elif value.isascii() and value.isdecimal():
                    normalized = value.lstrip("0") or "0"
                    if len(normalized) < len(str(MAX_SSE_EVENT_ID)) or (
                        len(normalized) == len(str(MAX_SSE_EVENT_ID))
                        and normalized <= str(MAX_SSE_EVENT_ID)
                    ):
                        event_id = int(normalized)
                    else:
                        event_id = None
                        event_id_valid = False
                else:
                    event_id = None
                    event_id_valid = False
            elif field == "data":
                data_lines.append(value)
                recognized_field = True

        if not recognized_field and not comment:
            return None

        data: dict[str, object] | None = None
        if data_lines:
            try:
                decoded = json.loads("\n".join(data_lines))
            except (TypeError, ValueError):
                pass
            else:
                if isinstance(decoded, dict):
                    data = decoded

        return ParsedSSEFrame(
            raw=raw,
            event=event,
            event_id=event_id,
            data=data,
            event_id_valid=event_id_valid,
        )


async def iter_sse_frames(
    chunks: AsyncIterable[bytes], *, max_frame_bytes: int
) -> AsyncIterator[ParsedSSEFrame]:
    decoder = SSEDecoder(max_frame_bytes=max_frame_bytes)
    async for chunk in chunks:
        for frame in decoder.feed(chunk):
            yield frame
    for frame in decoder.finish():
        yield frame


def frame_has_data_field(raw: bytes) -> bool:
    """Return whether an SSE frame contains a data field, including an empty one."""
    return any(
        line == b"data" or line.startswith(b"data:")
        for line in raw.replace(b"\r\n", b"\n").split(b"\n")
    )


def frame_generation_job_id(frame: ParsedSSEFrame) -> str | None:
    if not isinstance(frame.data, dict):
        return None
    value = frame.data.get("generationJobId")
    if not isinstance(value, str) or not value:
        return None
    return value


def public_frame_bytes(frame: ParsedSSEFrame) -> bytes | None:
    """Remove internal run IDs while preserving SSE framing and other fields.

    A malformed or non-JSON data frame is not safe to expose. Comments and
    data-less control frames remain byte-for-byte unchanged.
    """
    if frame.data is None:
        return frame.raw if not frame_has_data_field(frame.raw) else None

    def redact(value: object) -> tuple[object, bool]:
        if isinstance(value, dict):
            changed = False
            output: dict[object, object] = {}
            for key, item in value.items():
                if key == "runId":
                    changed = True
                    continue
                sanitized, item_changed = redact(item)
                output[key] = sanitized
                changed = changed or item_changed
            return output, changed
        if isinstance(value, list):
            output_list = []
            changed = False
            for item in value:
                sanitized, item_changed = redact(item)
                output_list.append(sanitized)
                changed = changed or item_changed
            return output_list, changed
        return value, False

    sanitized, changed = redact(frame.data)
    if not changed:
        return frame.raw

    delimiter = b"\r\n\r\n" if frame.raw.endswith(b"\r\n\r\n") else b"\n\n"
    try:
        payload = frame.raw[: -len(delimiter)]
        text = payload.decode("utf-8")
    except UnicodeDecodeError:
        return None

    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.replace("\r\n", "\n").split("\n")
    data_index: int | None = None
    preserved: list[str] = []
    for line in lines:
        if line == "data" or line.startswith("data:"):
            if data_index is None:
                data_index = len(preserved)
            continue
        preserved.append(line)
    if data_index is None:
        return None
    preserved.insert(
        data_index,
        "data: "
        + json.dumps(sanitized, ensure_ascii=False, separators=(",", ":")),
    )
    return newline.join(preserved).encode("utf-8") + delimiter


def normalize_public_frame(
    frame: ParsedSSEFrame, state: RelayContractState
) -> NormalizedStreamFrame:
    """Validate one private frame and build its canonical public representation."""
    if _is_comment_frame(frame):
        return NormalizedStreamFrame(
            raw=b": keepalive\n\n",
            event=None,
            event_id=None,
            generation_job_id=None,
            attempt=None,
            data=None,
        )
    if not frame.event_id_valid:
        raise UpstreamProtocolError("invalid SSE event id")
    if frame.event not in _PUBLIC_EVENTS:
        raise UpstreamProtocolError("unknown SSE event")

    event = frame.event
    assert event is not None
    durable = event in _DURABLE_EVENTS
    if durable and frame.event_id is None:
        raise UpstreamProtocolError("durable event requires id")
    if not durable and frame.event_id is not None:
        raise UpstreamProtocolError("ephemeral event cannot have id")
    if frame.event_id is not None:
        if frame.event_id < state.last_event_id:
            return _ignored_frame(event, frame.event_id)
        if frame.event_id == state.last_event_id and state.last_event_id != 0:
            return _ignored_frame(event, frame.event_id)

    if frame.data is None:
        raise UpstreamProtocolError("event data must be a JSON object")
    if not _belongs_to_expected_turn(state, frame.data):
        # 남의 턴 프레임이다. run 단위 재생은 run 전체를 처음부터 흘리므로 오프닝과
        # 다른 턴의 프레임이 섞여 온다. 계약 검사는 이 턴의 종류로 프레임을 재단하니,
        # 남의 프레임을 그대로 넘기면 첫 프레임에서 죽는다.
        return _ignored_frame(event, frame.event_id)
    if not _frame_job_is_current(state, event, frame.data):
        # 턴 번호로는 가릴 수 없는 커밋 전 턴(실패 커밋 포함)도 잡 아이디는 알고 있다.
        # run 재생이 함께 흘리는 다른 턴과 다른 시도의 프레임을 여기서 가리고, 계약
        # 검사는 내 잡의 프레임만 재단한다.
        return _ignored_frame(event, frame.event_id)
    data = _normalize_event_data(event, frame.data)
    _validate_operation_contract(state, event, data)
    generation_job_id = _required_string(data, "generationJobId")
    if event in _EPHEMERAL_EVENTS or event == "assessment_ready":
        # 일시 프레임은 자기 시도 번호를 들고 오지 않는다. 지금 중계 중인 시도에
        # 속하므로 그 값을 채워 내보낸다 — 앱은 초안에서도 attempt 를 대조해,
        # 비어 있으면 프로토콜 위반으로 보고 복구 모드로 빠진다. 칩(`assessment_ready`)
        # 도 마찬가지다 — chat-svc 계약에 `attempt` 가 없고, 지금 중계 중인 시도에
        # 속한다(충돌 1).
        attempt = state.attempt
        # 자리도 지킨다. 중계 바이트는 키 순서까지 계약이라, 뒤에 덧붙이면 같은
        # 내용인데 다른 프레임이 된다 — `turnNo` 다음이 그 자리다.
        data = {
            "generationJobId": data["generationJobId"],
            "turnNo": data["turnNo"],
            "attempt": attempt,
            **{
                k: v
                for k, v in data.items()
                if k not in ("generationJobId", "turnNo", "attempt")
            },
        }
    else:
        attempt = _required_positive_int(data, "attempt")

    if state.attempt > 0 and attempt < state.attempt:
        if frame.event_id is not None:
            state.last_event_id = frame.event_id
        return _ignored_frame(event, frame.event_id, generation_job_id, attempt)

    # 스트림의 identity 를 세우는 프레임. 생성 턴은 `accepted` 가, 이미 준비된 턴
    # (저작 첫 마디 — chat-svc 가 콘텐츠로 들고 있어 생성 시도가 없다)은
    # `output_ready` 하나가 그 역할을 한다. 준비된 턴은 오프닝에만 있다.
    seeds_identity = event == "accepted" or _is_ready_opening_seed(state, event)
    if seeds_identity:
        execution_mode = _execution_mode_of(data)
        _validate_accepted_identity(
            state,
            generation_job_id=generation_job_id,
            attempt=attempt,
            execution_mode=execution_mode,
        )
    else:
        if state.attempt == 0 or state.generation_job_id is None:
            raise UpstreamProtocolError("accepted must be the first business event")
        if attempt != state.attempt:
            raise UpstreamProtocolError("event attempt does not match current attempt")
        if generation_job_id != state.generation_job_id:
            raise UpstreamProtocolError("event job does not match current attempt")

    if state.terminal and event != "assessment_ready":
        # 칩(`assessment_ready`)은 종단 뒤에 정상적으로 온다 — chat-svc 계약이 그렇게
        # 적혀 있다. 그 하나만 예외로 두고, 종단 상태는 그대로 유지한다(칩이 왔다고 이
        # 턴의 종단이 무효가 되는 것이 아니다). 다른 이벤트는 예전처럼 계약 위반이다.
        raise UpstreamProtocolError("event followed terminal")

    terminal = event in {"output_ready", "failed"}
    if event == "output_ready" and "openingAssetId" in data:
        # 저작 첫 마디의 음성. 정본은 voice-svc 오프닝 발행 기록 UUID(`openingAssetId`)다 — 그건 비동기로
        # voice-svc 를 물어야 하므로 여기서는 `audioUrl: null` 자리만 잡고 `resolve_frame_audio` 가 채운다.
        data["audioUrl"] = _resolve_audio_ref(data["openingAssetId"])
    raw = _canonical_frame(event, frame.event_id, data)

    if seeds_identity:
        state.generation_job_id = generation_job_id
        state.attempt = attempt
        if execution_mode is not None:
            state.execution_mode = execution_mode
        state.allow_next_attempt = False
    if frame.event_id is not None:
        state.last_event_id = frame.event_id
    if terminal:
        state.terminal = True

    return NormalizedStreamFrame(
        raw=raw,
        event=event,
        event_id=frame.event_id,
        generation_job_id=generation_job_id,
        attempt=attempt,
        data=data,
        terminal=terminal,
        run_event=frame.data.get("runEvent") if terminal else None,
    )


def _is_comment_frame(frame: ParsedSSEFrame) -> bool:
    if (
        frame.event is not None
        or frame.event_id is not None
        or frame.data is not None
        or frame_has_data_field(frame.raw)
    ):
        return False
    try:
        text = frame.raw.decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError:
        return False
    lines = [line for line in text.split("\n") if line]
    return bool(lines) and all(line.startswith(":") for line in lines)


def _ignored_frame(
    event: str,
    event_id: int | None,
    generation_job_id: str | None = None,
    attempt: int | None = None,
) -> NormalizedStreamFrame:
    return NormalizedStreamFrame(
        raw=b"",
        event=event,
        event_id=event_id,
        generation_job_id=generation_job_id,
        attempt=attempt,
        data=None,
        ignored=True,
    )


def _is_ready_opening_seed(state: RelayContractState, event: str) -> bool:
    """`accepted` 없이 `output_ready` 로 시작하는 준비된 오프닝인가.

    원장이 아직 비어 있을 때(attempt 0, job 없음)만 해당한다. 전달이 끝나 원장에
    identity 가 묶인 뒤의 재수신은 일반 경로(attempt·job 대조)로 간다.
    """
    return (
        event == "output_ready"
        and StreamOperationKind(state.operation_kind) is StreamOperationKind.OPENING
        and state.attempt == 0
        and state.generation_job_id is None
    )


def _belongs_to_expected_turn(
    state: RelayContractState, frame_data: dict[str, object]
) -> bool:
    """이 프레임이 중계하려는 턴의 것인가.

    재생은 run 단위인데 이 턴의 번호를 알면 다른 턴의 프레임을 걸러낸다. 알 수 없거나
    `turnNo` 가 정수가 아니면 가리지 않는다 — 그 판정은 정규화가 맡는다.
    """
    if state.expected_turn_no is None:
        return True
    turn_no = frame_data.get("turnNo")
    if isinstance(turn_no, bool) or not isinstance(turn_no, int):
        return True
    return turn_no == state.expected_turn_no


def _frame_job_is_current(
    state: RelayContractState, event: str, frame_data: dict[str, object]
) -> bool:
    """이 프레임이 지금 중계하려는 시도의 잡에서 나온 것인가.

    유일한 예외는 재시도 수용이다: 다음 시도의 `accepted` 는 새 잡으로 신원을
    갱신하는 프레임이라, 계약 전환(allow_next_attempt)이 허용할 때만 통과한다.
    """
    if not state.replay:
        return True
    if state.generation_job_id is None:
        return True
    if frame_data.get("generationJobId") == state.generation_job_id:
        return True
    return (
        event == "accepted"
        and state.allow_next_attempt
        and type(frame_data.get("attempt")) is int
        and frame_data["attempt"] == state.attempt + 1
    )


def _execution_mode_of(data: dict[str, object]) -> GenerationExecutionMode | None:
    """`accepted` 에는 필수, 준비된 오프닝 `output_ready` 에는 선택이다."""
    value = data.get("executionMode")
    if value is None:
        return None
    return GenerationExecutionMode(str(value))


def is_opening_asset_id(value: object) -> bool:
    """voice-svc 오프닝 자산 UUID 인가 — 소문자 canonical 형식만(chat-svc·voice-svc 와 같은 규칙)."""
    if not isinstance(value, str):
        return False
    try:
        return str(uuid.UUID(value)) == value
    except ValueError:
        return False


def _resolve_audio_ref(opening_asset_id: object) -> str | None:
    """동기 단계의 `audioUrl` — 언제나 None 자리다.

    `openingAssetId` 의 정본은 voice-svc 오프닝 발행 기록 UUID 이고 그것은 비동기로 voice-svc 를
    물어야 풀린다(`resolve_frame_audio`). UUID 가 아닌 값(옛 배치의 객체 키 — D2 이전 run 의
    스냅샷)은 CDN 주소로 조립하지 않는다: 그 객체는 삭제됐고, 404 주소보다 null(자막만)이 맞다.
    """
    return None


def opening_asset_id_of(frame: NormalizedStreamFrame) -> str | None:
    """오프닝 `output_ready` 가 든 voice-svc 발행 기록 UUID(`openingAssetId`). 아니면 None."""
    if frame.event != "output_ready" or frame.data is None:
        return None
    opening_asset_id = frame.data.get("openingAssetId")
    if not is_opening_asset_id(opening_asset_id):
        return None
    return opening_asset_id  # type: ignore[return-value]


def with_audio_url(
    frame: NormalizedStreamFrame, audio_url: str | None
) -> NormalizedStreamFrame:
    """`audioUrl` 을 채운 사본. 공개 바이트(`raw`)를 같은 정규 형식으로 다시 직렬화한다."""
    assert frame.event is not None and frame.data is not None
    data = dict(frame.data)
    data["audioUrl"] = audio_url
    return replace(frame, raw=_canonical_frame(frame.event, frame.event_id, data), data=data)


def _validate_accepted_identity(
    state: RelayContractState,
    *,
    generation_job_id: str,
    attempt: int,
    execution_mode: GenerationExecutionMode | None,
) -> None:
    if state.attempt == 0:
        if state.generation_job_id is not None or state.execution_mode is not None:
            raise UpstreamProtocolError("unaccepted state contains upstream identity")
        return
    if attempt == state.attempt:
        if generation_job_id != state.generation_job_id or (
            execution_mode is not None and execution_mode != state.execution_mode
        ):
            raise UpstreamProtocolError("accepted identity conflicts with ledger")
        return
    if attempt == state.attempt + 1 and state.allow_next_attempt:
        return
    raise UpstreamProtocolError("accepted attempt transition is not allowed")


def _validate_operation_contract(
    state: RelayContractState, event: str, data: dict[str, object]
) -> None:
    turn_no = data["turnNo"]
    if isinstance(turn_no, bool) or not isinstance(turn_no, int) or turn_no < 0:
        raise UpstreamProtocolError("turnNo must be a non-negative integer")
    kind = StreamOperationKind(state.operation_kind)
    if kind is StreamOperationKind.MESSAGE:
        if turn_no <= 0:
            raise UpstreamProtocolError("turnNo must be a positive integer")
        if event == "output_ready" and "source" in data:
            raise UpstreamProtocolError("message output_ready cannot include source")
        if event == "output_ready" and ("openingAssetId" in data or "executionMode" in data):
            raise UpstreamProtocolError(
                "message output_ready cannot include opening fields"
            )
        return
    if turn_no != 0:
        raise UpstreamProtocolError("opening turnNo must be 0")
    if event == "output_ready":
        try:
            OpeningSource(data.get("source"))
        except ValueError as exc:
            raise UpstreamProtocolError("opening output_ready source is invalid") from exc


def _normalize_event_data(
    event: str, source: dict[str, object]
) -> dict[str, object]:
    common: dict[str, object] = {
        "generationJobId": _required_string(source, "generationJobId"),
        "turnNo": _required_non_negative_int(source, "turnNo"),
    }
    # 일시 프레임에는 `attempt` 가 없다. 그 자리를 `draftId` 가 대신하고, 저쪽 계약이
    # 그렇게 적혀 있다("ephemeral event라서 SSE id가 없다"). 요구하면 초안이 흐르기
    # 시작하는 순간 매 턴 스트림이 끊기고 복구 왕복이 한 번씩 더 붙는다.
    # 칩(`assessment_ready`)도 `attempt` 가 없다 — 일시 프레임과 같은 이유다.
    # 프레임의 `attempt` 는 중계 상태의 값으로 채운다(normalize_public_frame).
    if event not in _EPHEMERAL_EVENTS and event != "assessment_ready":
        common["attempt"] = _required_positive_int(source, "attempt")
    if event == "accepted":
        common["status"] = _required_string(source, "status")
        try:
            common["executionMode"] = GenerationExecutionMode(
                _required_string(source, "executionMode")
            ).value
        except ValueError as exc:
            raise UpstreamProtocolError("invalid execution mode") from exc
    elif event == "draft_delta":
        common.update(
            {
                "draftId": _required_string(source, "draftId"),
                "seq": _required_non_negative_int(source, "seq"),
                "text": _required_string(source, "text"),
            }
        )
    elif event == "draft_reset":
        common.update(
            {
                "discardedDraftId": _required_string(source, "discardedDraftId"),
                "reasonCode": _required_string(source, "reasonCode"),
            }
        )
    elif event == "sentence":
        common.update(
            {
                "seq": _required_non_negative_int(source, "seq"),
                "segmentId": _required_string(source, "segmentId"),
                "text": _required_string(source, "text"),
            }
        )
    elif event == "output_ready":
        common["segments"] = _segments(source)
        if "source" in source:
            common["source"] = _required_string(source, "source")
        # 준비된 오프닝(저작 첫 마디)만 갖는 키. 생성 시도가 없어 `accepted` 가 오지
        # 않으므로 실행 모드가 여기 실리고, 음성은 미디어 키로 온다(URL 은 우리가 푼다).
        if "executionMode" in source:
            try:
                common["executionMode"] = GenerationExecutionMode(
                    _required_string(source, "executionMode")
                ).value
            except ValueError as exc:
                raise UpstreamProtocolError("invalid execution mode") from exc
        # 발행 기록 UUID 의 이름은 `openingAssetId` 다(2026-09-07 이전 이름 `audioRef` 는 chat-svc
        # 배포 뒤 더 오지 않는다 — 폴백 제거).
        if "openingAssetId" in source:
            common["openingAssetId"] = _required_nullable_string(source, "openingAssetId")
    elif event == "failed":
        common["errorCode"] = _required_string(source, "errorCode")
        common["retryable"] = _required_bool(source, "retryable")
    elif event == "audio":
        common.update(
            {
                "seq": _required_non_negative_int(source, "seq"),
                "segmentId": _required_string(source, "segmentId"),
                "audioRef": _required_nullable_string(source, "audioRef"),
            }
        )
    elif event == "video":
        common.update(
            {
                "videoRef": _required_nullable_string(source, "videoRef"),
                "presetRef": _required_nullable_string(source, "presetRef"),
            }
        )
    elif event == "assessment_ready":
        # 칩의 속은 해석하지 않는다 — 점수·어휘·이유 코드는 chat-svc 의 몫이다
        # (SDD 09 §10). `affinity` 는 dict 인지만 확인하고, `reaction` 은 `None` 을
        # 허용하므로 있을 때만 그대로 넘긴다.
        common["affinity"] = _required_mapping(source, "affinity")
        if "reaction" in source:
            common["reaction"] = source["reaction"]
    else:  # pragma: no cover
        raise UpstreamProtocolError("unknown SSE event")
    return common


def _required_string(source: dict[str, object], key: str) -> str:
    value = source.get(key)
    if not isinstance(value, str) or not value.strip():
        raise UpstreamProtocolError(f"{key} must be a non-empty string")
    return value


def _required_nullable_string(source: dict[str, object], key: str) -> str | None:
    if key not in source:
        raise UpstreamProtocolError(f"{key} is required")
    value = source[key]
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise UpstreamProtocolError(f"{key} must be null or a non-empty string")
    return value


def _required_positive_int(source: dict[str, object], key: str) -> int:
    value = source.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise UpstreamProtocolError(f"{key} must be a positive integer")
    return value


def _required_non_negative_int(source: dict[str, object], key: str) -> int:
    value = source.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise UpstreamProtocolError(f"{key} must be a non-negative integer")
    return value


def _required_bool(source: dict[str, object], key: str) -> bool:
    value = source.get(key)
    if not isinstance(value, bool):
        raise UpstreamProtocolError(f"{key} must be boolean")
    return value


def _required_mapping(source: dict[str, object], key: str) -> dict[str, object]:
    """Require a JSON object without inspecting what is inside it.

    칩(`assessment_ready`)의 `affinity` 는 우리가 해석하지 않는 블록이다. dict 인지만
    확인하고 속은 그대로 흘린다 — 점수 계산은 chat-svc 의 몫이다(SDD 09 §10).
    """
    value = source.get(key)
    if not isinstance(value, dict):
        raise UpstreamProtocolError(f"{key} must be an object")
    return value


def _segments(source: dict[str, object]) -> list[dict[str, object]]:
    value = source.get("segments")
    if not isinstance(value, list) or not value:
        raise UpstreamProtocolError("segments must be a non-empty list")
    normalized: list[dict[str, object]] = []
    for segment in value:
        if not isinstance(segment, dict):
            raise UpstreamProtocolError("segment must be an object")
        normalized.append(
            {
                "segmentId": _required_string(segment, "segmentId"),
                "text": _required_string(segment, "text"),
            }
        )
    return normalized


def _canonical_frame(
    event: str, event_id: int | None, data: dict[str, object]
) -> bytes:
    lines: list[str] = []
    if event_id is not None:
        lines.append(f"id: {event_id}")
    lines.append(f"event: {event}")
    lines.append(
        "data: " + json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    )
    return ("\n".join(lines) + "\n\n").encode("utf-8")
