import pytest

from app.services.chat_stream.sse import SSEDecoder, iter_sse_frames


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
