"""The team file-area routes: list / download (plan M1-8).

Same shape as `kernel_routes` and `team_routes`: a validated `RouteSpec`
table shared with the contract inventory, and a tri-state `handle()`.

The upload route is removed: OpenHisAI4S is database/knowledge-graph
driven, so the team file area is read-only (list / download).

Role rules (team mode): guests are read-nothing here (D3 — replay only);
members and admins may list and download. With team mode off the
routes work whenever `OPENAI4S_DATA_ROOTS` is configured, behind the same
credential gate as every other route.
"""

from __future__ import annotations

import json
import os
import tempfile
from typing import Any
from urllib.parse import quote

from . import contract, team_policy
from .file_area import FileAreaError

_LIST = contract.RouteSpec("files.list", "GET", r"/files", mutates=False)
_DOWNLOAD = contract.RouteSpec(
    "files.download", "GET", r"/files/download", mutates=False
)

ROUTES = contract.validate_routes((_LIST, _DOWNLOAD))

_PATH_PREFIX = "/files"


def _refuse(self, error: FileAreaError) -> None:
    self._json({"error": str(error), "code": error.code}, error.status)


def _reader(self) -> str | None:
    """The member a read is scoped to, or None for admin / single-user.

    Shared space stays shared; another member's personal area does not.
    An admin sees everything, matching the rest of the team surface.
    """
    identity = getattr(self, "_team_identity", None)
    if identity is None or identity.is_admin:
        return None
    return str(identity.username)


def _guest_blocked(self, team_auth: Any) -> bool:
    if team_auth is None:
        return False
    identity = getattr(self, "_team_identity", None)
    if identity is not None and identity.role == "guest":
        self._json({"error": "guests are replay-only", "code": "guest_readonly"}, 403)
        return True
    return False


def handle(
    self, method: str, sub: str, q: dict, file_area: Any, team_auth: Any
) -> bool:
    """Answer a file-area route, or report that this group does not own it."""
    if not sub.split("?")[0].startswith(_PATH_PREFIX):
        return False
    if _DOWNLOAD.match(method, sub):
        if _guest_blocked(self, team_auth):
            return True
        raw = (q.get("path") or [""])[0]
        try:
            target = file_area.resolve_download(raw, reader=_reader(self))
        except FileAreaError as error:
            _refuse(self, error)
            return True
        self._stream_file(
            target,
            "application/octet-stream",
            extra={
                "Content-Disposition": (
                    "attachment; filename*=UTF-8''" + quote(target.name)
                )
            },
        )
        return True
    if _LIST.match(method, sub):
        if _guest_blocked(self, team_auth):
            return True
        raw = (q.get("path") or [""])[0]
        try:
            payload = (
                file_area.list_dir(raw, reader=_reader(self))
                if raw
                else file_area.list_roots()
            )
        except FileAreaError as error:
            _refuse(self, error)
            return True
        self._json(payload)
        return True
    return False
