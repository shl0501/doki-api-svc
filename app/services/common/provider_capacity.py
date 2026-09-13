"""Shared API classification/clip admission immediately around provider calls."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from contextlib import asynccontextmanager

from app.services.common.capacity import BoundedBudget, CapacityExceeded

logger = logging.getLogger(__name__)


class ProviderBudget:
    def __init__(self, settings):
        self.settings = settings
        self.concurrent = BoundedBudget(settings.api_provider_max_concurrent,
            max_waiters=settings.api_provider_max_waiters,
            wait_seconds=settings.api_provider_wait_seconds)
        self.starts = deque()
        self.tokens = 0
        self.next_start = 0.0

    async def reserve(self, tokens):
        settings = self.settings
        rpm, tpm = settings.api_provider_rpm, settings.api_provider_tpm
        if settings.api_provider_capacity_mode == "off":
            return
        deadline = time.monotonic() + settings.api_provider_wait_seconds
        while True:
            now = time.monotonic()
            while self.starts and self.starts[0][0] <= now - 60:
                self.tokens -= self.starts.popleft()[1]
            delay = max(0.0, self.next_start - now) if rpm else 0.0
            if tpm and self.tokens + tokens > tpm:
                delay = max(delay, (self.starts[0][0] + 60 - now) if self.starts else 60)
            if settings.api_provider_capacity_mode == "shadow":
                logger.info("provider.capacity_shadow would_reject=%s bounded_output=%s",
                            bool(delay), settings.api_provider_output_token_reserve is not None)
                # Bound telemetry state too. Entries after 4096/min collapse into
                # the latest bucket, conservatively extending their lifetime.
                if len(self.starts) >= 4096:
                    timestamp, previous = self.starts.pop()
                    self.starts.append((now, previous + tokens))
                else:
                    self.starts.append((now, tokens))
                self.tokens += tokens
                if rpm:
                    self.next_start = max(now, self.next_start) + 60 / rpm
                return
            if delay == 0:
                self.starts.append((now, tokens))
                self.tokens += tokens
                self.next_start = now + 60 / rpm
                return
            if now + delay > deadline:
                raise CapacityExceeded("provider rate or token budget exhausted")
            await asyncio.sleep(delay)

    @asynccontextmanager
    async def permit(self, kwargs):
        async with self.concurrent.permit():
            # UTF-8 bytes conservatively bound text tokens without silently
            # assuming a tokenizer for a different provider/model. Include the
            # structured schema and message framing in the reservation.
            material = dict(kwargs)
            schema = material.get("response_format")
            if isinstance(schema, type) and hasattr(schema, "model_json_schema"):
                material["response_format"] = schema.model_json_schema()
            input_bound = len(json.dumps(material, ensure_ascii=False).encode()) + 1024
            output = self.settings.api_provider_output_token_reserve or 0
            await self.reserve(input_bound + output)
            if self.settings.api_provider_capacity_mode == "enforce":
                kwargs["max_completion_tokens"] = output
            yield


_budget = None
_loop = None
_profile = None


def get_provider_budget(settings):
    global _budget, _loop, _profile
    loop = asyncio.get_running_loop()
    profile = tuple(getattr(settings, name) for name in (
        "api_provider_capacity_mode", "api_provider_max_concurrent", "api_provider_max_waiters",
        "api_provider_wait_seconds", "api_provider_rpm", "api_provider_tpm",
        "api_provider_output_token_reserve",
    ))
    if _budget is None or _loop is not loop:
        _budget, _loop, _profile = ProviderBudget(settings), loop, profile
    elif _profile != profile:
        # In-process callers cannot manufacture a fresh quota by constructing
        # another client with different limits. Config changes require restart.
        raise ValueError("API provider capacity profile differs within process")
    return _budget
