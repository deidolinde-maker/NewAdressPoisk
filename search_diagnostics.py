"""Network evidence for the standalone address search test."""
from __future__ import annotations

import time
from dataclasses import dataclass, field

if __package__:
    from .network import AddressSearchNetwork, SearchRequest
else:
    from network import AddressSearchNetwork, SearchRequest


@dataclass
class Lookup:
    event: SearchRequest
    started: float = field(default_factory=time.monotonic)
    headers_ms: int | None = None
    elapsed_ms: int | None = None
    failure: str | None = None

    def elapsed(self) -> int:
        return round((time.monotonic() - self.started) * 1000)

    def snapshot(self) -> dict:
        if self.failure:
            state = "requestfailed"
        elif self.event.status is not None and self.event.status >= 400:
            state = "http_error"
        elif self.elapsed_ms is None:
            state = "pending" if self.headers_ms is None else "receiving_body"
        else:
            state = "completed" if self.event.response_text is not None else "body_unavailable"
        return dict(state=state, failure=self.failure, headers_ms=self.headers_ms,
                    elapsed_ms=self.elapsed() if self.elapsed_ms is None else self.elapsed_ms)


class SearchDiagnostics(AddressSearchNetwork):
    def __init__(self, page):
        super().__init__(page)
        # Equal URLs can be in flight at the same time, especially on retries.
        self.lookups = {}

    def start(self):
        super().start()
        self.page.on("requestfailed", self._on_failed)
        self.page.on("requestfinished", self._on_finished)

    def stop(self):
        self.page.remove_listener("requestfailed", self._on_failed)
        self.page.remove_listener("requestfinished", self._on_finished)
        super().stop()

    def _on_request(self, request):
        previous = len(self.requests)
        super()._on_request(request)
        if len(self.requests) > previous:
            self.lookups[request] = Lookup(self.requests[-1])

    def _on_response(self, response):
        lookup = self.lookups.get(response.request)
        if lookup is not None:
            lookup.headers_ms = lookup.elapsed()
            lookup.event.status = response.status

    def _on_finished(self, request):
        lookup = self.lookups.get(request)
        if lookup is not None:
            lookup.elapsed_ms = lookup.elapsed()
            # Reading a streaming response at header time can stall the UI wait.
            response = request.response()
            if response is not None:
                lookup.event.record_response(response)

    def _on_failed(self, request):
        lookup = self.lookups.get(request)
        if lookup is not None:
            lookup.elapsed_ms = lookup.elapsed()
            lookup.failure = request.failure or "unknown network error"

    def events(self):
        return [{**lookup.event.to_dict(), **lookup.snapshot()} for lookup in self.lookups.values()]

    def summary(self) -> str:
        latest = {lookup.event.kind: lookup for lookup in self.lookups.values()}
        parts = []
        for kind, lookup in latest.items():
            info = lookup.snapshot()
            status = f"HTTP {lookup.event.status}" if lookup.event.status is not None else "no HTTP status"
            reason = f" ({lookup.failure})" if lookup.failure else ""
            parts.append(f"{kind} {lookup.event.endpoint_variant}: {info['state']}{reason}, "
                         f"{status}, {info['elapsed_ms']} ms")
        return " | ".join(parts) or "no address lookup observed"
