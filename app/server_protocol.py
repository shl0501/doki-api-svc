"""Production transport abort for bounded SSE observers on both Uvicorn parsers."""
from __future__ import annotations

import weakref

from uvicorn.protocols.http.h11_impl import H11Protocol

RESPONSE_ABORT_EXTENSION = "rqc.response_abort"


class _ResponseAbortProtocol:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._response_generation = 0
        original_app = self.app
        protocol_ref = weakref.ref(self)

        async def bounded_app(scope, receive, send):
            protocol = protocol_ref()
            cycle = getattr(send, "__self__", None)
            if protocol is None or getattr(cycle, "scope", None) is not scope:
                raise RuntimeError("server response abort requires its exact request cycle")
            protocol._response_generation += 1
            generation = protocol._response_generation
            cycle_ref = weakref.ref(cycle)
            del cycle

            def abort():
                owner, request = protocol_ref(), cycle_ref()
                if (owner is None or request is None
                        or owner._response_generation != generation):
                    return False
                owner._response_generation += 1
                request.disconnected = True
                request.message_event.set()
                owner.flow.resume_writing()
                # close() can retain an undrainable TCP write buffer indefinitely.
                owner.transport.abort()
                return True

            extension = {"version": 1, "abort": abort}
            extensions = scope.setdefault("extensions", {})
            extensions[RESPONSE_ABORT_EXTENSION] = extension
            try:
                await original_app(scope, receive, send)
            finally:
                if extensions.get(RESPONSE_ABORT_EXTENSION) is extension:
                    del extensions[RESPONSE_ABORT_EXTENSION]
                if protocol._response_generation == generation:
                    protocol._response_generation += 1

        self.app = bounded_app

    def connection_lost(self, exc):
        self._response_generation += 1
        super().connection_lost(exc)


class BoundedH11Protocol(_ResponseAbortProtocol, H11Protocol):
    pass


try:
    from uvicorn.protocols.http.httptools_impl import HttpToolsProtocol
except ImportError:
    BoundedHttpToolsProtocol = None
else:
    class BoundedHttpToolsProtocol(_ResponseAbortProtocol, HttpToolsProtocol):
        pass


def auto_protocol():
    """Match Uvicorn auto: prefer installed httptools, otherwise h11."""
    return BoundedHttpToolsProtocol or BoundedH11Protocol
