"""Side-effect-free source plugin contracts."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable

from openai4s.proactive.models import ProactiveError, SourceBatch


class SourceError(ProactiveError):
    def __init__(self, code: str, retryable: bool, safe_message: str):
        self.safe_message = str(safe_message)
        super().__init__(code, self.safe_message, retryable)


@runtime_checkable
class SourceContext(Protocol):
    def his_query(self, spec: Mapping[str, Any]) -> Mapping[str, Any]: ...

    def science_search(
        self, database: str, query: str, **kwargs: Any
    ) -> Mapping[str, Any]: ...

    def screen(self, value: Any, source: str) -> Any: ...

    def clock_ms(self) -> int: ...


@runtime_checkable
class Source(Protocol):
    kind: str

    def validate_config(self, config: Mapping[str, Any]) -> Mapping[str, Any]: ...

    def poll(
        self, ctx: SourceContext, cursor: Mapping[str, Any], now_ms: int
    ) -> SourceBatch: ...

    def close(self) -> None: ...
