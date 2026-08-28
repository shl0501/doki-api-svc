import json
from collections.abc import AsyncIterable, AsyncIterator

from app.services.chat_stream.types import ParsedSSEFrame


MAX_SSE_EVENT_ID = 2**63 - 1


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
