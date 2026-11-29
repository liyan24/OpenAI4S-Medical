"""Authenticated REST adapters for proactive research work orders."""

from __future__ import annotations

import json
from typing import Any, Mapping

from openai4s.proactive.models import ProactiveError
from openai4s.server import contract
from openai4s.server.errors import GatewayError

_TICKETS = contract.RouteSpec(
    "proactive.tickets", "GET", r"/proactive/tickets", mutates=False
)
_TICKET = contract.RouteSpec(
    "proactive.ticket", "GET", r"/proactive/tickets/([^/]+)", mutates=False
)
_SUGGESTIONS = contract.RouteSpec(
    "proactive.suggestions", "GET", r"/proactive/suggestions", mutates=False
)
_REQUESTS = contract.RouteSpec(
    "proactive.requests", "POST", r"/proactive/requests", mutates=True
)
_ACCEPT = contract.RouteSpec(
    "proactive.accept", "POST", r"/proactive/evals/([^/]+)/accept", mutates=True
)
_STOP = contract.RouteSpec(
    "proactive.stop", "POST", r"/proactive/tickets/([^/]+)/stop", mutates=True
)
_RESUME = contract.RouteSpec(
    "proactive.resume", "POST", r"/proactive/tickets/([^/]+)/resume", mutates=True
)
_RESOLVE = contract.RouteSpec(
    "proactive.resolve", "POST", r"/proactive/attentions/([^/]+)/resolve", mutates=True
)
_SOURCES = contract.RouteSpec(
    "proactive.sources", "GET", r"/proactive/sources", mutates=False
)
_POLICY = contract.RouteSpec(
    "proactive.policy", "GET", r"/proactive/policies/current", mutates=False
)
_POLICY_PUT = contract.RouteSpec(
    "proactive.policy.put", "PUT", r"/proactive/policies", mutates=True
)

ROUTES = contract.validate_routes(
    (
        _TICKETS,
        _TICKET,
        _SUGGESTIONS,
        _REQUESTS,
        _ACCEPT,
        _STOP,
        _RESUME,
        _RESOLVE,
        _SOURCES,
        _POLICY,
        _POLICY_PUT,
    )
)


def handle(self: Any, method: str, sub: str, q: dict, store: Any, runtime: Any) -> bool:
    path = sub.split("?")[0]
    if not path.startswith("/proactive/"):
        return False
    if runtime is None or not getattr(runtime, "enabled", False):
        raise GatewayError(
            404, "proactive work orders are disabled", "proactive_disabled"
        )
    service = runtime.service()
    actor = _actor(self)
    if (match := _TICKETS.match(method, path)) is not None:
        del match
        self._json(
            service.status(
                actor,
                status=_query_one(q, "status"),
                limit=_limit(q),
                cursor=_query_one(q, "cursor"),
            )
        )
        return True
    if (match := _TICKET.match(method, path)) is not None:
        ticket_id = match.group(1)
        visible = service.status(actor, ticket_id=ticket_id, limit=1)["tickets"]
        if not visible:
            raise GatewayError(404, "proactive ticket not found")
        self._json(_ticket_detail(store.proactive, visible[0]))
        return True
    if _SUGGESTIONS.match(method, path) is not None:
        self._json(
            service.status(
                actor,
                status="suggested",
                limit=_limit(q),
                cursor=_query_one(q, "cursor"),
            )
        )
        return True
    if _SOURCES.match(method, path) is not None:
        self._json(
            {"sources": [_source(row) for row in store.proactive.list_sources()]}
        )
        return True
    if _POLICY.match(method, path) is not None:
        policy = store.proactive.get_active_policy()
        if policy is None:
            raise GatewayError(404, "no active proactive policy")
        self._json(_policy(policy))
        return True
    try:
        if _POLICY_PUT.match(method, path) is not None:
            body = _body(self)
            if not actor.get("admin"):
                raise GatewayError(403, "policy activation requires an admin")
            version = body.get("version")
            if type(version) is not int or version < 1:
                raise GatewayError(400, "version must be a positive integer")
            content = body.get("content")
            if not isinstance(content, Mapping):
                raise GatewayError(400, "content must be an object")
            draft = store.proactive.insert_policy_draft(
                version,
                content,
                str(body.get("change_summary") or "operator policy update"),
                str(actor.get("actor_id") or "admin"),
                supersedes_id=body.get("supersedes_id"),
            )
            activated = store.proactive.activate_policy(draft["policy_version_id"])
            self._json(_policy(activated))
            return True
        if _REQUESTS.match(method, path) is not None:
            result = service.submit_request(actor, _body(self))
            self._json(result, 202)
            return True
        if (match := _ACCEPT.match(method, path)) is not None:
            body = _body(self)
            decision = store.proactive._one(
                "SELECT * FROM proactive_decisions WHERE eval_id=?", (match.group(1),)
            )
            if decision is None:
                raise GatewayError(404, "proactive decision not found")
            result = service.accept(
                decision["decision_id"],
                _required_text(body, "expected_policy_version"),
                _required_text(body, "expected_trigger_sha256"),
                body.get("mandate_ack"),
                actor,
                _idempotency_key(self, body),
            )
            self._json(result, 202)
            return True
        if (match := _STOP.match(method, path)) is not None:
            body = _body(self)
            result = service.stop(
                match.group(1),
                _required_revision(body),
                _required_text(body, "reason"),
                actor,
                _idempotency_key(self, body),
            )
            self._json(result, 202)
            return True
        if (match := _RESUME.match(method, path)) is not None:
            body = _body(self)
            result = service.resume(
                match.group(1),
                _required_revision(body),
                (
                    body.get("request")
                    if isinstance(body.get("request"), (str, Mapping))
                    else ""
                ),
                actor,
                _idempotency_key(self, body),
            )
            self._json(result, 202)
            return True
        if (match := _RESOLVE.match(method, path)) is not None:
            body = _body(self)
            result = service.resolve_attention(
                match.group(1),
                _required_text(body, "expected_manifest_sha256"),
                _required_text(body, "resolution"),
                _required_text(body, "comment", allow_blank=True),
                actor,
                _idempotency_key(self, body),
            )
            self._json(result)
            return True
    except ProactiveError as error:
        raise _gateway_error(error) from error
    return False


def _actor(handler: Any) -> Any:
    identity = getattr(handler, "_team_identity", None)
    if identity is not None:
        return {
            "actor_id": str(identity.user_id),
            "admin": bool(
                getattr(identity, "is_admin", False) or identity.role == "admin"
            ),
        }
    from openai4s.execution_principal import resolve

    principal = resolve()
    return {"actor_id": principal.user_id or "local-user", "admin": principal.is_admin}


def _body(handler: Any) -> dict:
    body = handler._body()
    if not isinstance(body, dict):
        raise GatewayError(400, "request body must be an object")
    return body


def _idempotency_key(handler: Any, body: Mapping[str, Any]) -> str:
    value = body.get("idempotency_key") or handler.headers.get("Idempotency-Key")
    if not isinstance(value, str) or not value.strip():
        raise GatewayError(
            400, "idempotency_key is required", "invalid_idempotency_key"
        )
    return value


def _required_text(
    body: Mapping[str, Any], key: str, *, allow_blank: bool = False
) -> str:
    value = body.get(key)
    if not isinstance(value, str) or (not allow_blank and not value.strip()):
        raise GatewayError(400, f"{key} is required", "invalid_request")
    return value


def _required_revision(body: Mapping[str, Any]) -> int:
    value = body.get("expected_revision")
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise GatewayError(
            400, "expected_revision must be a non-negative integer", "invalid_request"
        )
    return value


def _query_one(q: dict, key: str) -> str | None:
    value = (q.get(key) or [None])[0]
    return str(value) if value not in (None, "") else None


def _limit(q: dict) -> int:
    raw = _query_one(q, "limit")
    if raw is None:
        return 20
    try:
        return int(raw)
    except ValueError as error:
        raise GatewayError(400, "limit must be an integer", "invalid_limit") from error


def _ticket_detail(repository: Any, ticket: Mapping[str, Any]) -> dict[str, Any]:
    mandate = repository._one(
        "SELECT * FROM proactive_mandates WHERE mandate_id=?", (ticket["mandate_id"],)
    )
    decision = repository.get_decision(ticket["decision_id"])
    evaluation = repository.get_eval(decision["eval_id"]) if decision else None
    trigger = (
        repository._one(
            "SELECT evidence_json FROM proactive_triggers WHERE trigger_id=?",
            (evaluation["trigger_id"],),
        )
        if evaluation
        else None
    )
    try:
        evidence = json.loads(trigger["evidence_json"]) if trigger else []
    except (TypeError, ValueError):
        evidence = []
    return {
        "ticket": ticket,
        "mandate": mandate,
        "assignments": repository.list_assignments(ticket["ticket_id"]),
        "reports": repository.list_reports(ticket["ticket_id"]),
        "evidence": evidence[:100],
    }


def _source(row: Mapping[str, Any]) -> dict[str, Any]:
    keys = (
        "source_id",
        "kind",
        "name",
        "enabled",
        "mode",
        "cursor_revision",
        "next_poll_at",
        "last_poll_at",
        "last_success_at",
        "last_error_code",
        "last_error_at",
        "consecutive_errors",
        "created_at",
        "updated_at",
    )
    return {key: row.get(key) for key in keys}


def _policy(row: Mapping[str, Any]) -> dict[str, Any]:
    try:
        content = json.loads(row["content_json"])
    except (TypeError, ValueError) as error:
        raise GatewayError(
            409, "active policy content is invalid", "policy_conflict"
        ) from error
    return {
        "policy_version_id": row["policy_version_id"],
        "version": row["version"],
        "content_sha256": row["content_sha256"],
        "activated_at": row["activated_at"],
        "content": content,
    }


def _gateway_error(error: ProactiveError) -> GatewayError:
    code = error.code
    if code in ("unauthorized_actor", "scope_denied", "disabled"):
        status = 403
    elif code in ("not_found", "source_not_found"):
        status = 404
    elif code.startswith("invalid_") or code in (
        "mandate_ack_required",
        "root_frame_required",
    ):
        status = 400
    elif code in ("scope_expansion", "state_conflict"):
        status = 409
    else:
        status = 409
    return GatewayError(status, error.message, code)


__all__ = ["ROUTES", "handle"]
