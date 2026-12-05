"""One-call capabilities for DAG dependency materialisation."""

from __future__ import annotations

import contextvars
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterator, Mapping


@dataclass(frozen=True)
class DependencyCapability:
    project_id: str
    target_frame_id: str
    source_version_id: str


_CURRENT: contextvars.ContextVar[DependencyCapability | None] = contextvars.ContextVar(
    "routing_dependency_capability", default=None
)


@contextmanager
def allow_dependency_materialisation(
    *, project_id: str, target_frame_id: str, source_version_id: str
) -> Iterator[None]:
    token = _CURRENT.set(
        DependencyCapability(project_id, target_frame_id, source_version_id)
    )
    try:
        yield
    finally:
        _CURRENT.reset(token)


def capability_allows(
    method: str, args: list[Any], frame_id: str, project_id: str
) -> bool:
    capability = _CURRENT.get()
    if capability is None or method != "materialise_artifact":
        return False
    spec = args[0] if args and isinstance(args[0], Mapping) else {}
    return (
        capability.project_id == project_id
        and capability.target_frame_id == frame_id
        and bool(spec.get("version_id"))
        and capability.source_version_id == str(spec.get("version_id"))
    )


__all__ = [
    "DependencyCapability",
    "allow_dependency_materialisation",
    "capability_allows",
]
