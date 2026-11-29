"""Execution-local Mandate context for proactive SessionRunner turns."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Iterator


@dataclass(frozen=True)
class ProactiveExecutionContext:
    ticket_id: str
    assignment_id: str
    mandate_id: str
    mandate_sha256: str
    policy_version_id: str
    worker_slot: str
    actor_id: str
    require_plan: bool
    require_result_review: bool
    recovery_note: str | None = None
    allowed_methods: frozenset[str] | None = None
    max_rows: int = 10_000


_CURRENT: ContextVar[ProactiveExecutionContext | None] = ContextVar(
    "openai4s_proactive_execution", default=None
)


def current_proactive_execution() -> ProactiveExecutionContext | None:
    return _CURRENT.get()


@contextmanager
def bind_proactive_execution(ctx: ProactiveExecutionContext) -> Iterator[None]:
    token = _CURRENT.set(ctx)
    try:
        yield
    finally:
        _CURRENT.reset(token)


__all__ = [
    "ProactiveExecutionContext",
    "bind_proactive_execution",
    "current_proactive_execution",
]
