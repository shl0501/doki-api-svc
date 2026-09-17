import pytest

from app.services.chat_stream.sse import (
    SSEDecoder,
    iter_sse_frames,
    normalize_public_frame,
)
from app.services.chat_stream.types import (
    GenerationExecutionMode,
    ParsedSSEFrame,
    RelayContractState,
    UpstreamProtocolError,
)


def test_decoder_waits_for_a_complete_utf8_frame_and_preserves_raw_bytes():
    decoder = SSEDecoder(max_frame_bytes=262_144)
    korean_text = "안녕".encode()

    assert (
        decoder.feed(
            b'id: 4\nevent: draft_delta\ndata: {"text":"' + korean_text[:1]
        )
        == ()
    )

    frames = decoder.feed(korean_text[1:] + b'"}\n\n')

    assert len(frames) == 1
    assert frames[0].raw.endswith(b"\n\n")
    assert frames[0].event == "draft_delta"
    assert frames[0].event_id == 4
    assert frames[0].data == {"text": "안녕"}


def test_decoder_emits_multiple_frames_from_one_chunk():
    decoder = SSEDecoder(max_frame_bytes=262_144)

    frames = decoder.feed(
        b'event: accepted\ndata: {"generationJobId":"g1"}\n\n'
        b'id: 5\nevent: output_ready\ndata: {"segments":[]}\n\n'
    )

    assert [(frame.event_id, frame.event) for frame in frames] == [
        (None, "accepted"),
        (5, "output_ready"),
    ]


def test_decoder_parses_crlf_without_changing_raw_bytes():
    decoder = SSEDecoder(max_frame_bytes=262_144)
    raw = b'id: 9\r\nevent: failed\r\ndata: {"code":"E"}\r\n\r\n'

    frames = decoder.feed(raw)

    assert frames[0].raw == raw
    assert frames[0].event == "failed"
    assert frames[0].event_id == 9
    assert frames[0].data == {"code": "E"}


def test_decoder_preserves_comment_keepalive_frames_as_raw_events():
    decoder = SSEDecoder(max_frame_bytes=262_144)
    raw = b": keepalive\n\n"

    frames = decoder.feed(raw)

    assert len(frames) == 1
    assert frames[0].raw == raw
    assert frames[0].event is None
    assert frames[0].event_id is None
    assert frames[0].data is None


def test_decoder_allows_absent_event_and_non_numeric_id():
    decoder = SSEDecoder(max_frame_bytes=262_144)

    frames = decoder.feed(b'id: not-a-number\ndata: {"text":"hello"}\n\n')

    assert frames[0].event is None
    assert frames[0].event_id is None
    assert frames[0].event_id_valid is False
    assert frames[0].data == {"text": "hello"}


def test_decoder_treats_empty_id_as_an_absent_cursor():
    decoder = SSEDecoder(max_frame_bytes=262_144)

    frames = decoder.feed(b"id:\nevent: ping\n\n")

    assert frames[0].event_id is None
    assert frames[0].event_id_valid is True


@pytest.mark.parametrize("event_id", ["-1", str(2**63), "9223372036854775808"])
def test_decoder_rejects_event_ids_outside_signed_bigint_range(event_id):
    decoder = SSEDecoder(max_frame_bytes=262_144)

    frames = decoder.feed(
        f"id: {event_id}\nevent: sentence\ndata: {{}}\n\n".encode()
    )

    assert frames[0].event_id is None
    assert frames[0].event_id_valid is False


def test_decoder_concatenates_data_lines_and_keeps_invalid_json_raw():
    decoder = SSEDecoder(max_frame_bytes=262_144)

    frames = decoder.feed(b"data: {\ndata: not-json\n\n")

    assert frames[0].data is None
    assert frames[0].raw == b"data: {\ndata: not-json\n\n"


def test_decoder_discards_an_incomplete_frame_at_eof():
    decoder = SSEDecoder(max_frame_bytes=262_144)

    assert decoder.feed(b'event: draft_delta\ndata: {"text":"unfinished"}') == ()
    assert decoder.finish() == ()


def test_decoder_rejects_an_oversized_frame_before_decoding():
    decoder = SSEDecoder(max_frame_bytes=8)

    with pytest.raises(ValueError, match="SSE frame exceeds max_frame_bytes"):
        decoder.feed(b"data: too large\n\n")


async def test_iter_sse_frames_decodes_async_chunks():
    async def chunks():
        yield b"event: accepted\n"
        yield b'data: {"ok":true}\n\n'

    frames = [
        frame
        async for frame in iter_sse_frames(chunks(), max_frame_bytes=262_144)
    ]

    assert [(frame.event, frame.data) for frame in frames] == [
        ("accepted", {"ok": True})
    ]


def _contract_state(**overrides):
    values = {
        "generation_job_id": None,
        "attempt": 0,
        "execution_mode": None,
        "last_event_id": 0,
    }
    values.update(overrides)
    return RelayContractState(**values)


def _decoded(raw: bytes):
    frames = SSEDecoder(max_frame_bytes=262_144).feed(raw)
    assert len(frames) == 1
    return frames[0]


def test_normalizer_whitelists_and_canonicalizes_current_attempt_frames():
    state = _contract_state()
    accepted = normalize_public_frame(
        _decoded(
            b'id: 1\r\nevent: accepted\r\ndata: {"generationJobId":"job-1",'
            b'"turnNo":1,"status":"accepted","attempt":1,'
            b'"executionMode":"inline","runId":"secret"}\r\n\r\n'
        ),
        state,
    )
    draft = normalize_public_frame(
        _decoded(
            b'event: draft_delta\ndata: {"generationJobId":"job-1",'
            b'"turnNo":1,"attempt":1,"draftId":"draft-1","seq":0,'
            b'"text":"hi","provider":"secret"}\n\n'
        ),
        state,
    )

    assert accepted.raw == (
        b'id: 1\nevent: accepted\ndata: {"generationJobId":"job-1",'
        b'"turnNo":1,"attempt":1,"status":"accepted",'
        b'"executionMode":"inline"}\n\n'
    )
    assert draft.raw == (
        b'event: draft_delta\ndata: {"generationJobId":"job-1",'
        b'"turnNo":1,"attempt":1,"draftId":"draft-1","seq":0,'
        b'"text":"hi"}\n\n'
    )
    assert draft.event_id is None
    assert b"runId" not in accepted.raw
    assert b"provider" not in draft.raw


def test_normalizer_rejects_terminal_before_accepted_and_job_identity_change():
    with pytest.raises(UpstreamProtocolError, match="accepted"):
        normalize_public_frame(
            _decoded(
                b'id: 1\nevent: output_ready\ndata: {"generationJobId":"job-1",'
                b'"turnNo":1,"attempt":1,"segments":['
                b'{"segmentId":"s1","text":"early"}]}\n\n'
            ),
            _contract_state(),
        )

    state = _contract_state(
        generation_job_id="job-1", attempt=1, last_event_id=5
    )
    replay = normalize_public_frame(
        _decoded(
            b'id: 4\nevent: sentence\ndata: {"generationJobId":"job-1",'
            b'"turnNo":1,"attempt":1,"seq":0,"segmentId":"s1",'
            b'"text":"seen"}\n\n'
        ),
        state,
    )
    assert replay.ignored is True

    with pytest.raises(UpstreamProtocolError, match="job"):
        normalize_public_frame(
            _decoded(
                b'id: 6\nevent: sentence\ndata: {"generationJobId":"job-2",'
                b'"turnNo":1,"attempt":1,"seq":0,"segmentId":"s1",'
                b'"text":"wrong"}\n\n'
            ),
            state,
        )


def test_normalizer_rejects_non_whitelisted_event_and_durable_draft():
    with pytest.raises(UpstreamProtocolError):
        normalize_public_frame(
            _decoded(b'event: provider_debug\ndata: {"secret":"x"}\n\n'),
            _contract_state(),
        )
    with pytest.raises(UpstreamProtocolError, match="ephemeral"):
        normalize_public_frame(
            _decoded(
                b'id: 2\nevent: draft_delta\ndata: {"generationJobId":"j",'
                b'"turnNo":1,"attempt":1,"draftId":"d","seq":0,'
                b'"text":"x"}\n\n'
            ),
            _contract_state(),
        )


def test_draft_delta_without_attempt_is_relayed():
    """일시 프레임에는 `attempt` 가 없다. 그것을 요구하면 매 턴 스트림이 끊긴다.

    chat-svc 계약이 그렇게 적혀 있다 — `draft_delta`·`draft_reset` 은 ephemeral 이라
    SSE `id` 도 `attempt` 도 없고, 그 자리를 `draftId` 가 대신한다. 요구하던 동안에는
    초안이 흐르는 도중 UPSTREAM_PROTOCOL_ERROR 로 끊기고 복구 왕복이 한 번씩 더 붙어,
    답이 늦게 오는 것으로 보였다.
    """
    state = RelayContractState(
        generation_job_id="gen_1",
        attempt=1,
        execution_mode=GenerationExecutionMode.WORKER,
        last_event_id=7,
    )
    frame = ParsedSSEFrame(
        raw=b"event: draft_delta\n",
        event="draft_delta",
        event_id=None,
        data={
            "generationJobId": "gen_1",
            "runId": "run_1",
            "turnNo": 1,
            "draftId": "draft_1",
            "seq": 0,
            "text": "안녕",
        },
    )

    normalized = normalize_public_frame(frame, state)

    assert not normalized.ignored
    assert normalized.event == "draft_delta"
    # 지금 중계 중인 시도에 속한다.
    assert normalized.attempt == 1
    assert b"draft_delta" in normalized.raw
    # 커서는 움직이지 않는다 — 일시 프레임은 재접속 지점이 아니다.
    assert state.last_event_id == 7


def _opening_state(**overrides):
    from app.services.chat_stream.types import StreamOperationKind

    values = {"operation_kind": StreamOperationKind.OPENING}
    values.update(overrides)
    return _contract_state(**values)


def test_ready_opening_output_ready_seeds_identity_and_legacy_key_gets_no_url(monkeypatch):
    """저작 첫 마디는 생성 시도가 없다 — `accepted` 없이 `output_ready` 하나로 끝난다.

    그 프레임이 스트림의 identity(job·attempt·실행 모드)를 세운다. D2 이전 run 의 스냅샷이 든
    옛 객체 키 모양의 `openingAssetId` 는 CDN 주소로 조립하지 않는다 — 객체가 삭제됐으니 `audioUrl: null`.
    """
    from app.config import get_settings

    monkeypatch.setenv("CDN_BASE_URL", "https://cdn.example.test")
    get_settings.cache_clear()
    try:
        state = _opening_state()
        ready = normalize_public_frame(
            _decoded(
                b'id: 7\nevent: output_ready\ndata: {"generationJobId":"gen_1",'
                b'"runId":"run_1","turnNo":0,"attempt":1,"executionMode":"inline",'
                b'"segments":[{"segmentId":"character-0","text":"\xec\x95\x88\xeb\x85\x95"}],'
                b'"source":"pinned","openingAssetId":"api-svc/characters/2/openings/stage-1.mp3"}\n\n'
            ),
            state,
        )
    finally:
        get_settings.cache_clear()

    assert ready.terminal is True
    assert ready.generation_job_id == "gen_1"
    assert state.generation_job_id == "gen_1"
    assert state.attempt == 1
    assert state.execution_mode is GenerationExecutionMode.INLINE
    assert state.last_event_id == 7
    assert state.terminal is True
    assert ready.raw == (
        b'id: 7\nevent: output_ready\ndata: {"generationJobId":"gen_1","turnNo":0,'
        b'"attempt":1,"segments":[{"segmentId":"character-0","text":"\xec\x95\x88\xeb\x85\x95"}],'
        b'"source":"pinned","executionMode":"inline",'
        b'"openingAssetId":"api-svc/characters/2/openings/stage-1.mp3",'
        b'"audioUrl":null}\n\n'
    )
    assert b"runId" not in ready.raw


def test_ready_opening_with_uuid_audio_ref_leaves_audio_url_null_for_async_resolution(
    monkeypatch,
):
    """voice-svc 오프닝 자산 UUID 는 동기 단계에서 풀 수 없다 — `audioUrl: null` 자리만 잡는다.

    채우는 것은 중계의 `resolve_frame_audio` 다. 여기서 CDN 주소를 조립해 버리면
    `https://cdn/<uuid>` 라는 존재하지 않는 주소가 앱에 나간다.
    """
    from app.config import get_settings
    from app.services.chat_stream.sse import (
        is_opening_asset_id,
        opening_asset_id_of,
        with_audio_url,
    )

    opening_id = "3da9908e-7876-4fca-a515-dafd50a459af"
    monkeypatch.setenv("CDN_BASE_URL", "https://cdn.example.test")
    get_settings.cache_clear()
    try:
        state = _opening_state()
        ready = normalize_public_frame(
            _decoded(
                b'id: 7\nevent: output_ready\ndata: {"generationJobId":"gen_1",'
                b'"runId":"run_1","turnNo":0,"attempt":1,"executionMode":"inline",'
                b'"segments":[{"segmentId":"character-0","text":"hi"}],'
                b'"source":"pinned","openingAssetId":"' + opening_id.encode() + b'"}\n\n'
            ),
            state,
        )
    finally:
        get_settings.cache_clear()

    assert ready.raw.endswith(
        b'"openingAssetId":"' + opening_id.encode() + b'","audioUrl":null}\n\n'
    )
    assert opening_asset_id_of(ready) == opening_id

    filled = with_audio_url(ready, f"https://cdn.example.test/voice-svc/public/openings/{opening_id}.mp3")
    assert filled.raw == (
        b'id: 7\nevent: output_ready\ndata: {"generationJobId":"gen_1","turnNo":0,'
        b'"attempt":1,"segments":[{"segmentId":"character-0","text":"hi"}],'
        b'"source":"pinned","executionMode":"inline",'
        b'"openingAssetId":"' + opening_id.encode() + b'",'
        b'"audioUrl":"https://cdn.example.test/voice-svc/public/openings/' + opening_id.encode() + b'.mp3"}\n\n'
    )
    assert filled.terminal is True and filled.event_id == 7 and filled.generation_job_id == "gen_1"
    # 원본은 불변이다.
    assert b'"audioUrl":null' in ready.raw

    # canonical 소문자만 UUID 로 본다 — 나머지는 voice-svc 를 묻지 않고 audioUrl null 이다.
    assert is_opening_asset_id(opening_id) is True
    for not_canonical in (
        opening_id.upper(),
        "{" + opening_id + "}",
        "urn:uuid:" + opening_id,
        opening_id.replace("-", ""),
        "api-svc/characters/2/openings/stage-1.mp3",
        None,
    ):
        assert is_opening_asset_id(not_canonical) is False, not_canonical


def test_ready_opening_without_execution_mode_or_audio_is_still_accepted():
    """지금 배포된 chat-svc 는 실행 모드도 음성 키도 싣지 않는다 — 그 출력도 받는다."""
    state = _opening_state()
    ready = normalize_public_frame(
        _decoded(
            b'id: 3\nevent: output_ready\ndata: {"generationJobId":"gen_1",'
            b'"turnNo":0,"attempt":1,"segments":[{"segmentId":"s","text":"hi"}],'
            b'"source":"pinned"}\n\n'
        ),
        state,
    )

    assert ready.terminal is True
    assert state.generation_job_id == "gen_1"
    assert state.attempt == 1
    assert state.execution_mode is None
    assert b"audioUrl" not in ready.raw


def test_ready_opening_with_null_audio_ref_emits_null_url():
    state = _opening_state()
    ready = normalize_public_frame(
        _decoded(
            b'id: 3\nevent: output_ready\ndata: {"generationJobId":"gen_1",'
            b'"turnNo":0,"attempt":1,"segments":[{"segmentId":"s","text":"hi"}],'
            b'"source":"pinned","openingAssetId":null}\n\n'
        ),
        state,
    )

    assert b'"openingAssetId":null,"audioUrl":null' in ready.raw


def test_bound_opening_replays_output_ready_through_the_regular_path():
    """전달이 끝나 원장에 identity 가 묶인 뒤의 재수신은 attempt·job 대조로 간다."""
    state = _opening_state(
        generation_job_id="gen_1",
        attempt=1,
        execution_mode=GenerationExecutionMode.INLINE,
        last_event_id=0,
    )
    ready = normalize_public_frame(
        _decoded(
            b'id: 3\nevent: output_ready\ndata: {"generationJobId":"gen_1",'
            b'"turnNo":0,"attempt":1,"segments":[{"segmentId":"s","text":"hi"}],'
            b'"source":"pinned"}\n\n'
        ),
        state,
    )
    assert ready.terminal is True

    with pytest.raises(UpstreamProtocolError, match="job"):
        normalize_public_frame(
            _decoded(
                b'id: 4\nevent: output_ready\ndata: {"generationJobId":"gen_2",'
                b'"turnNo":0,"attempt":1,"segments":[{"segmentId":"s","text":"hi"}],'
                b'"source":"pinned"}\n\n'
            ),
            _opening_state(
                generation_job_id="gen_1",
                attempt=1,
                execution_mode=GenerationExecutionMode.INLINE,
            ),
        )


def test_message_stream_never_seeds_identity_from_output_ready():
    """준비된 턴은 오프닝에만 있다. 일반 턴이 `output_ready` 로 시작하면 계약 위반."""
    with pytest.raises(UpstreamProtocolError, match="accepted"):
        normalize_public_frame(
            _decoded(
                b'id: 1\nevent: output_ready\ndata: {"generationJobId":"gen_1",'
                b'"turnNo":1,"attempt":1,"segments":[{"segmentId":"s","text":"hi"}]}\n\n'
            ),
            _contract_state(),
        )
    with pytest.raises(UpstreamProtocolError, match="opening fields"):
        normalize_public_frame(
            _decoded(
                b'id: 5\nevent: output_ready\ndata: {"generationJobId":"gen_1",'
                b'"turnNo":1,"attempt":1,"segments":[{"segmentId":"s","text":"hi"}],'
                b'"openingAssetId":"chat/openings/x.mp3"}\n\n'
            ),
            _contract_state(
                generation_job_id="gen_1",
                attempt=1,
                execution_mode=GenerationExecutionMode.INLINE,
            ),
        )


def test_ready_opening_with_opening_asset_id_is_the_canonical_name(monkeypatch):
    """chat-svc 는 발행 기록 UUID 를 `openingAssetId` 로 낸다(2026-09-07 이름 변경).

    옛 이름 `audioRef` 는 더 읽지 않는다(chat-svc 배포 뒤 폴백 제거) — 값이 UUID 여도 무시한다. 둘 다 오면
    새 이름만 본다. 값 자체의 규칙(소문자 canonical UUID)은 같다.
    """
    from app.config import get_settings
    from app.services.chat_stream.sse import opening_asset_id_of, with_audio_url

    opening_id = "3da9908e-7876-4fca-a515-dafd50a459af"
    monkeypatch.setenv("CDN_BASE_URL", "https://cdn.example.test")
    get_settings.cache_clear()
    try:
        state = _opening_state()
        ready = normalize_public_frame(
            _decoded(
                b'id: 7\nevent: output_ready\ndata: {"generationJobId":"gen_1",'
                b'"runId":"run_1","turnNo":0,"attempt":1,"executionMode":"inline",'
                b'"segments":[{"segmentId":"character-0","text":"hi"}],'
                b'"source":"pinned","openingAssetId":"' + opening_id.encode() + b'"}\n\n'
            ),
            state,
        )
    finally:
        get_settings.cache_clear()

    assert ready.raw.endswith(
        b'"openingAssetId":"' + opening_id.encode() + b'","audioUrl":null}\n\n'
    )
    assert b"audioRef" not in ready.raw
    assert opening_asset_id_of(ready) == opening_id

    filled = with_audio_url(
        ready, f"https://cdn.example.test/voice-svc/public/openings/{opening_id}.mp3"
    )
    assert filled.raw.endswith(
        b'"openingAssetId":"' + opening_id.encode() + b'",'
        b'"audioUrl":"https://cdn.example.test/voice-svc/public/openings/'
        + opening_id.encode()
        + b'.mp3"}\n\n'
    )

    # 옛 이름 `audioRef` 는 값이 UUID 여도 읽지 않고 공개 프레임에 싣지도 않는다(폴백 제거).
    both = normalize_public_frame(
        _decoded(
            b'id: 8\nevent: output_ready\ndata: {"generationJobId":"gen_1",'
            b'"turnNo":0,"attempt":1,"executionMode":"inline",'
            b'"segments":[{"segmentId":"character-0","text":"hi"}],'
            b'"source":"pinned","openingAssetId":null,'
            b'"audioRef":"' + opening_id.encode() + b'"}\n\n'
        ),
        _opening_state(),
    )
    assert opening_asset_id_of(both) is None
    assert b"audioRef" not in both.raw

    # 일반 턴의 output_ready 에는 여전히 오프닝 필드가 올 수 없다.
    with pytest.raises(UpstreamProtocolError, match="opening fields"):
        normalize_public_frame(
            _decoded(
                b'id: 5\nevent: output_ready\ndata: {"generationJobId":"gen_1",'
                b'"turnNo":1,"attempt":1,"segments":[{"segmentId":"s","text":"hi"}],'
                b'"openingAssetId":"' + opening_id.encode() + b'"}\n\n'
            ),
            _contract_state(
                generation_job_id="gen_1",
                attempt=1,
                execution_mode=GenerationExecutionMode.INLINE,
            ),
        )


def _assessment_frame(data: str) -> bytes:
    return f'id: 91\nevent: assessment_ready\ndata: {data}\n\n'.encode()


def _chip_state(**overrides):
    values = {
        "generation_job_id": "gen_01",
        "attempt": 2,
        "execution_mode": GenerationExecutionMode.WORKER,
        "last_event_id": 90,
    }
    values.update(overrides)
    return _contract_state(**values)


def test_assessment_ready_chip_is_relayed_with_state_attempt_and_key_order():
    """칩(`assessment_ready`)은 durable 이지만 `attempt` 를 들고 오지 않는다.

    chat-svc 의 `publish_assessment_ready` 는 `{generationJobId, runId, turnNo, affinity,
    reaction}` 만 발행한다. 요구하면 칩이 올 때마다 UPSTREAM_PROTOCOL_ERROR 로 죽어
    공략도 게이지가 앱까지 도달하지 못한다. 지금 중계 중인 시도에 속하므로 일시
    프레임과 같은 규칙으로 `state.attempt` 를 채운다. 중계 바이트는 키 순서까지
    계약이라 `attempt` 의 자리도 일시 프레임과 같다.
    """
    state = _chip_state()
    frame = _decoded(
        _assessment_frame(
            '{"generationJobId":"gen_01","runId":"run_01","turnNo":3,'
            '"affinity":{"score":42,"target":60},'
            '"reaction":{"polarity":"POSITIVE","category":"EXPRESSION",'
            '"turnTotal":5,"label":"표현이 통했어요"}}'
        )
    )

    normalized = normalize_public_frame(frame, state)

    assert not normalized.ignored
    assert normalized.event == "assessment_ready"
    assert normalized.terminal is False
    # 프레임에는 attempt 가 없지만 지금 중계 중인 시도 번호로 채워 나간다.
    assert normalized.attempt == 2
    assert list(normalized.data) == [
        "generationJobId",
        "turnNo",
        "attempt",
        "affinity",
        "reaction",
    ]
    # 우리가 해석하지 않는다 — 값도 모양도 그대로 흘린다.
    assert normalized.data["affinity"] == {"score": 42, "target": 60}
    assert normalized.data["reaction"] == {
        "polarity": "POSITIVE",
        "category": "EXPRESSION",
        "turnTotal": 5,
        "label": "표현이 통했어요",
    }
    assert normalized.raw == (
        'id: 91\nevent: assessment_ready\n'
        'data: {"generationJobId":"gen_01","turnNo":3,"attempt":2,'
        '"affinity":{"score":42,"target":60},'
        '"reaction":{"polarity":"POSITIVE","category":"EXPRESSION",'
        '"turnTotal":5,"label":"표현이 통했어요"}}\n\n'
    ).encode()
    # 중계 전용 키는 앱으로 새지 않는다.
    assert b"runId" not in normalized.raw
    assert b"run_01" not in normalized.raw


def test_assessment_ready_chip_with_null_reaction_is_relayed():
    """`reaction` 은 `null` 일 수 있다 — 있을 때만 그대로 넘긴다."""
    state = _chip_state()
    normalized = normalize_public_frame(
        _decoded(
            _assessment_frame(
                '{"generationJobId":"gen_01","runId":"run_01","turnNo":3,'
                '"affinity":{"score":42,"target":60},"reaction":null}'
            )
        ),
        state,
    )

    assert normalized.event == "assessment_ready"
    assert normalized.terminal is False
    assert list(normalized.data) == [
        "generationJobId",
        "turnNo",
        "attempt",
        "affinity",
        "reaction",
    ]
    assert normalized.data["reaction"] is None
    assert state.last_event_id == 91


def test_assessment_ready_chip_requires_object_affinity():
    with pytest.raises(UpstreamProtocolError, match="affinity"):
        normalize_public_frame(
            _decoded(
                _assessment_frame(
                    '{"generationJobId":"gen_01","turnNo":3,"affinity":42}'
                )
            ),
            _chip_state(),
        )


def test_assessment_ready_chip_requires_a_durable_event_id():
    with pytest.raises(UpstreamProtocolError, match="durable"):
        normalize_public_frame(
            _decoded(
                b'event: assessment_ready\ndata: {"generationJobId":"gen_01",'
                b'"turnNo":3,"affinity":{"score":42,"target":60}}\n\n'
            ),
            _chip_state(),
        )
