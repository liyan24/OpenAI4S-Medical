"""Narrow, Store-generation-aware application service for Host and REST adapters."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from typing import Any, Callable

from openai4s.proactive.engine import Command, ProactiveEngine
from openai4s.proactive.models import ProactiveError, new_id, scope_is_subset
from openai4s.proactive.policy import Gate, PolicyService, _actor_id
from openai4s.proactive.tickets import TicketService


class ProactiveService:
    def __init__(
        self,
        store_provider: Callable[[], Any],
        config: Any,
        *,
        engine: ProactiveEngine | None = None,
        root_frame_factory: Callable[[str, str, str], Any] | None = None,
    ):
        self._store_provider = store_provider
        self._config = config
        self._engine = engine if getattr(config, "enabled", False) else None
        self._root_frame_factory = root_frame_factory

    def status(
        self,
        actor: Any,
        ticket_id: str | None = None,
        root_frame_id: str | None = None,
        status: str | None = None,
        limit: int = 20,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        repository = self._repository()
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ProactiveError("invalid_request", "limit must be in [1, 50]")
        if status not in (None, "open", "ended", "waiting", "attention", "suggested"):
            raise ProactiveError(
                "invalid_request", "unsupported proactive status filter"
            )
        projects = self._projects(actor)
        roots = self._roots(actor)
        if ticket_id:
            ticket = repository.get_ticket(ticket_id)
            tickets = (
                [ticket] if ticket and self._visible(repository, ticket, actor) else []
            )
            if (
                root_frame_id
                and tickets
                and tickets[0]["root_frame_id"] != root_frame_id
            ):
                tickets = []
            if (
                status in ("open", "ended")
                and tickets
                and tickets[0]["status"] != status
            ):
                tickets = []
        else:
            tickets = []
            if projects is None:
                candidates = repository.list_tickets(
                    root_frame_id=root_frame_id,
                    status=status if status in ("open", "ended") else None,
                    limit=200,
                    cursor=cursor,
                )
                tickets = [
                    row for row in candidates if self._visible(repository, row, actor)
                ]
            else:
                for project_id in sorted(projects):
                    candidates = repository.list_tickets(
                        root_frame_id=root_frame_id,
                        project_id=project_id,
                        status=status if status in ("open", "ended") else None,
                        limit=200,
                        cursor=cursor,
                    )
                    tickets.extend(
                        row
                        for row in candidates
                        if self._visible(repository, row, actor)
                    )
                tickets.sort(
                    key=lambda row: (row["updated_at"], row["ticket_id"]), reverse=True
                )
        if roots is not None:
            tickets = [row for row in tickets if row["root_frame_id"] in roots]
        if status == "waiting":
            tickets = [row for row in tickets if row["phase"] == "waiting"]
        elif status in ("attention", "suggested"):
            tickets = []
        tickets = tickets[:limit]

        suggestions = []
        if status not in ("open", "ended", "waiting", "attention"):
            for decision in repository.list_suggestions(limit=200):
                context = self._suggestion_context(repository, decision)
                if context is not None and self._suggestion_visible(context, actor):
                    suggestions.append(decision)
                if len(suggestions) >= limit:
                    break

        attentions = []
        if status not in ("open", "ended", "waiting", "suggested"):
            candidates = repository.list_open_attentions(
                root_frame_id=root_frame_id, limit=200
            )
            for attention in candidates:
                ticket = repository.get_ticket(attention["ticket_id"])
                if ticket and self._visible(repository, ticket, actor):
                    attentions.append(attention)
                if len(attentions) >= limit:
                    break
        active = repository.get_active_policy()
        return {
            "tickets": tickets,
            "suggestions": suggestions,
            "attentions": attentions,
            "next_cursor": tickets[-1]["ticket_id"] if len(tickets) == limit else None,
            "policy_version": active["policy_version_id"] if active else None,
        }

    def submit_request(self, actor: Any, request: Mapping[str, Any]) -> dict[str, Any]:
        """Ingest one authenticated doctor request and run its first Eval.

        This is the push entry of the doctor_request Source: the request is
        normalized into an idempotent Trigger, its batch is committed with the
        source cursor through the Engine, and the resulting Eval is decided by
        the ordinary Gate/Assessment path. It never creates a Ticket by itself
        — a person must still accept the Decision.
        """
        if self._engine is None:
            raise ProactiveError("disabled", "proactive work orders are disabled")
        from openai4s.proactive.intake import IntakeService
        from openai4s.proactive.models import SourceBatch
        from openai4s.proactive.sources.doctor_request import DoctorRequestSource

        actor_id = _actor_id(actor)
        if not actor_id:
            raise ProactiveError(
                "unauthorized_actor", "an authenticated actor is required"
            )
        repository = self._repository()
        policy = PolicyService(repository, self._config).get_active()
        source = DoctorRequestSource({"enabled": True})
        values = dict(request or {})
        values.setdefault("expected_policy_version", policy["policy_version_id"])
        event = source.from_request(actor_id, values)
        row = repository._one(
            "SELECT * FROM proactive_sources WHERE kind='doctor_request' AND name='requests'"
        )
        if row is None:
            row = repository.upsert_source(
                "doctor_request",
                "requests",
                {"allowed_projects": [values["project_id"]]},
                enabled=True,
                mode=str(self._config.mode),
            )
        else:
            config = json.loads(row["config_json"])
            allowed = set(config.get("allowed_projects") or ())
            if values["project_id"] not in allowed:
                allowed.add(values["project_id"])
                row = repository.upsert_source(
                    "doctor_request",
                    "requests",
                    {**config, "allowed_projects": sorted(allowed)},
                    source_id=row["source_id"],
                    enabled=True,
                    mode=str(self._config.mode),
                )
        batch = SourceBatch(
            events=(event,), next_cursor={}, batch_key=event.external_id
        )
        intake_result = self._write(
            "intake.accept_batch",
            {"source_id": row["source_id"], "batch": batch},
            lambda: IntakeService(repository),
        )
        evals = self._engine._services.get("evals")
        if evals is None:
            raise ProactiveError(
                "unavailable", "the assessment service is not configured"
            )
        now_ms = (
            repository._clock_ms()
            if hasattr(repository, "_clock_ms")
            else int(time.time() * 1000)
        )
        eval_result = self._write("evals.run_once", {"now_ms": now_ms}, lambda: evals)
        return {
            "intake": intake_result,
            "eval": eval_result,
            "policy_version": policy["policy_version_id"],
        }

    def accept(
        self,
        decision_id: str,
        expected_policy_version: str,
        expected_trigger_sha256: str,
        mandate_ack: bool,
        actor: Any,
        idempotency_key: str,
    ) -> dict[str, Any]:
        payload = {
            "decision_id": decision_id,
            "expected_policy_version": expected_policy_version,
            "expected_trigger_sha256": expected_trigger_sha256,
            "mandate_ack": mandate_ack,
            "actor": actor,
            "idempotency_key": idempotency_key,
        }
        ticket = self._write("tickets.accept", payload, self._tickets)
        return {"ticket": ticket}

    def stop(
        self,
        ticket_id: str,
        expected_revision: int,
        reason: str,
        actor: Any,
        idempotency_key: str,
    ) -> dict[str, Any]:
        payload = {
            "ticket_id": ticket_id,
            "expected_revision": expected_revision,
            "reason": reason,
            "idempotency_key": idempotency_key,
            "actor": actor,
        }
        ticket = self._write("tickets.stop", payload, self._tickets)
        return {"ticket": ticket}

    def resume(
        self,
        ticket_id: str,
        expected_revision: int,
        request: str | Mapping[str, Any],
        actor: Any,
        idempotency_key: str,
    ) -> dict[str, Any]:
        return self._continue_request(
            ticket_id,
            request,
            actor,
            idempotency_key,
            expected_revision=expected_revision,
        )

    def followup(
        self,
        ticket_id: str,
        request: str | Mapping[str, Any],
        actor: Any,
        idempotency_key: str,
    ) -> dict[str, Any]:
        return self._continue_request(
            ticket_id,
            request,
            actor,
            idempotency_key,
            followup_only=True,
        )

    def _continue_request(
        self,
        ticket_id: str,
        request: str | Mapping[str, Any],
        actor: Any,
        idempotency_key: str,
        *,
        expected_revision: int | None = None,
        followup_only: bool = False,
    ) -> dict[str, Any]:
        repository = self._repository()
        actor_id = _actor_id(actor)
        tickets = self._tickets()
        tickets._key(idempotency_key)
        ticket = repository.get_ticket(ticket_id)
        if ticket is None:
            raise ProactiveError("not_found", f"ticket not found: {ticket_id}")
        subscription = tickets._authorize_ticket(ticket, actor_id)
        kind = "followup" if followup_only or ticket["status"] != "ended" else "resume"
        mandate = repository._one(
            "SELECT * FROM proactive_mandates WHERE mandate_id=?",
            (ticket["mandate_id"],),
        )
        original_scope = json.loads(mandate["scope_json"])
        (
            requested_scope,
            request_json,
            scope_digest,
        ) = tickets._request_details(request, original_scope, kind)
        existing_input = repository._one(
            "SELECT * FROM proactive_inputs WHERE actor_id=? AND client_request_id=?",
            (actor_id, idempotency_key),
        )
        if existing_input is not None:
            tickets._check_input_replay(
                existing_input, ticket_id, request_json, scope_digest, kind
            )
            return self._replay_input(
                repository, existing_input, ticket, actor_id, idempotency_key
            )
        if kind == "resume":
            if ticket["status"] != "ended":
                raise ProactiveError(
                    "state_conflict", "only an ended ticket can be resumed"
                )
            if ticket["revision"] != expected_revision:
                raise ProactiveError(
                    "revision_conflict", "ticket changed before resume"
                )
        elif ticket["status"] != "open" or ticket["phase"] not in (
            "waiting",
            "blocked",
        ):
            raise ProactiveError(
                "state_conflict", "only a waiting or blocked ticket accepts follow-up"
            )
        if subscription["project_id"] != ticket["project_id"]:
            raise ProactiveError(
                "scope_denied", "subscription project does not match ticket"
            )
        if requested_scope is not None and (
            not isinstance(requested_scope, Mapping)
            or not scope_is_subset(requested_scope, original_scope)
            or not scope_is_subset(original_scope, requested_scope)
        ):
            return self._expand_scope(
                repository,
                ticket,
                subscription,
                request,
                requested_scope,
                actor,
                actor_id,
                idempotency_key,
                request_json,
                scope_digest,
                kind,
            )
        payload = {
            "ticket_id": ticket_id,
            "request": request,
            "actor": actor,
            "idempotency_key": idempotency_key,
        }
        if kind == "resume":
            payload["expected_revision"] = expected_revision
        return self._write(f"tickets.{kind}", payload, self._tickets)

    @staticmethod
    def _replay_input(
        repository: Any,
        existing_input: Mapping[str, Any],
        ticket: Mapping[str, Any],
        actor_id: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        assignment = repository._one(
            "SELECT * FROM proactive_assignments WHERE input_id=?",
            (existing_input["input_id"],),
        )
        if assignment is not None:
            return {
                "ticket": repository.get_ticket(ticket["ticket_id"]),
                "assignment": assignment,
            }
        if existing_input["rejection_code"] == "scope_expansion_requires_eval":
            return ProactiveService._scope_expansion_result(
                repository, actor_id, ticket["ticket_id"], idempotency_key
            )
        raise ProactiveError("state_conflict", "input has no stored route result")

    def _expand_scope(
        self,
        repository: Any,
        ticket: Mapping[str, Any],
        subscription: Mapping[str, Any],
        request: str | Mapping[str, Any],
        requested_scope: Any,
        actor: Any,
        actor_id: str,
        idempotency_key: str,
        request_json: str,
        scope_digest: str,
        kind: str,
    ) -> dict[str, Any]:
        if not isinstance(requested_scope, Mapping):
            raise ProactiveError("invalid_request", "desired_scope must be an object")
        request_text = (
            request.get("request") if isinstance(request, Mapping) else request
        )
        request_id = self._scope_request_id(ticket["ticket_id"], idempotency_key)
        self.submit_request(
            actor,
            {
                "request_id": request_id,
                "title": f"Scope re-evaluation: {ticket['title']}",
                "request": request_text,
                "project_id": requested_scope.get("project_id"),
                "root_frame_id": None,
                "desired_scope": requested_scope,
                "mandate_ack": True,
            },
        )
        now = int(repository._clock_ms())
        with repository._lock, repository._transaction():
            existing = repository._one(
                "SELECT * FROM proactive_inputs WHERE actor_id=? AND client_request_id=?",
                (actor_id, idempotency_key),
            )
            if existing is None:
                repository._conn.execute(
                    "INSERT INTO proactive_inputs(input_id,ticket_id,subscription_id,"
                    "root_frame_id,actor_id,client_request_id,kind,body_json,scope_sha256,"
                    "status,rejection_code,created_at,consumed_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,'consumed',"
                    "'scope_expansion_requires_eval',?,?)",
                    (
                        new_id("inp"),
                        ticket["ticket_id"],
                        subscription["subscription_id"],
                        ticket["root_frame_id"],
                        actor_id,
                        idempotency_key,
                        kind,
                        request_json,
                        scope_digest,
                        now,
                        now,
                    ),
                )
            else:
                TicketService._check_input_replay(
                    existing,
                    ticket["ticket_id"],
                    request_json,
                    scope_digest,
                    kind,
                )
        return self._scope_expansion_result(
            repository, actor_id, ticket["ticket_id"], idempotency_key
        )

    @staticmethod
    def _scope_request_id(ticket_id: str, idempotency_key: str) -> str:
        return f"scope-expansion:{ticket_id}:{idempotency_key}"

    @staticmethod
    def _scope_expansion_result(
        repository: Any, actor_id: str, ticket_id: str, idempotency_key: str
    ) -> dict[str, Any]:
        external_id = f"{actor_id}:" + ProactiveService._scope_request_id(
            ticket_id, idempotency_key
        )
        trigger = repository._one(
            "SELECT t.* FROM proactive_triggers t JOIN proactive_sources s "
            "ON s.source_id=t.source_id WHERE s.kind='doctor_request' "
            "AND s.name='requests' AND t.idempotency_key=?",
            (external_id,),
        )
        evaluation = (
            repository._one(
                "SELECT * FROM proactive_evals WHERE trigger_id=?",
                (trigger["trigger_id"],),
            )
            if trigger is not None
            else None
        )
        decision = (
            repository._one(
                "SELECT * FROM proactive_decisions WHERE eval_id=?",
                (evaluation["eval_id"],),
            )
            if evaluation is not None
            else None
        )
        routed = decision or evaluation
        if routed is None:
            raise ProactiveError(
                "unavailable", "scope expansion Eval did not produce a route result"
            )
        return {"error": "scope_expansion_requires_eval", "eval": routed}

    def resolve_attention(
        self,
        report_id: str,
        expected_manifest_sha256: str,
        resolution: str,
        comment: str,
        actor: Any,
        idempotency_key: str,
    ) -> dict[str, Any]:
        if not isinstance(resolution, str) or not resolution.strip():
            raise ProactiveError("invalid_request", "attention resolution is required")
        if not isinstance(comment, str):
            raise ProactiveError("invalid_request", "attention comment must be text")
        if not isinstance(idempotency_key, str) or not idempotency_key.strip():
            raise ProactiveError(
                "invalid_idempotency_key", "idempotency_key is invalid"
            )
        repository = self._repository()
        report = repository._one(
            "SELECT * FROM proactive_reports WHERE report_id=?", (report_id,)
        )
        if report is None or report["attention_status"] not in ("open", "resolved"):
            raise ProactiveError("not_found", f"attention not found: {report_id}")
        ticket = repository.get_ticket(report["ticket_id"])
        if ticket is None or not self._visible(repository, ticket, actor):
            raise ProactiveError("scope_denied", "attention is outside caller scope")
        actor_id = _actor_id(actor)
        if not actor_id:
            raise ProactiveError(
                "unauthorized_actor", "an authenticated actor is required"
            )
        attention = repository.resolve_attention(
            report_id, expected_manifest_sha256, actor_id
        )
        return {"attention": attention}

    def _repository(self) -> Any:
        store = self._store_provider()
        return store.proactive if hasattr(store, "proactive") else store

    def _tickets(self) -> TicketService:
        repository = self._repository()
        return TicketService(
            repository,
            Gate(self._config, repository),
            PolicyService(repository, self._config),
            config=self._config,
            root_frame_factory=self._root_frame_factory,
        )

    def _write(
        self,
        command: str,
        payload: Mapping[str, Any],
        factory: Callable[[], Any],
    ) -> Any:
        service = factory()
        if self._engine is not None:
            command_payload = {**payload, "_bound_service": service}
            return self._engine.submit(Command(command, command_payload)).result()
        method = command.rsplit(".", 1)[1]
        return getattr(service, method)(**dict(payload))

    @staticmethod
    def _projects(actor: Any) -> set[str] | None:
        if not isinstance(actor, Mapping):
            return None
        if actor.get("admin") is True:
            return None
        for key in ("allowed_projects", "project_ids", "projects"):
            if key in actor:
                value = actor[key]
                if isinstance(value, str):
                    return {value}
                if isinstance(value, Sequence):
                    return {
                        (
                            str(item.get("project_id"))
                            if isinstance(item, Mapping)
                            else str(item)
                        )
                        for item in value
                    }
                return set()
        if actor.get("project_id"):
            return {str(actor["project_id"])}
        return None

    @staticmethod
    def _roots(actor: Any) -> set[str] | None:
        if not isinstance(actor, Mapping) or actor.get("admin") is True:
            return None
        roots = actor.get("root_frame_ids")
        if roots is None:
            return None
        return {roots} if isinstance(roots, str) else set(roots)

    def _visible(self, repository: Any, ticket: Mapping[str, Any], actor: Any) -> bool:
        projects = self._projects(actor)
        roots = self._roots(actor)
        if projects is not None and ticket["project_id"] not in projects:
            return False
        if roots is not None and ticket["root_frame_id"] not in roots:
            return False
        if (
            projects is None
            and roots is None
            and not (isinstance(actor, Mapping) and actor.get("admin") is True)
        ):
            actor_id = _actor_id(actor)
            if ticket["created_by"] != actor_id:
                subscription = repository._one(
                    "SELECT 1 AS visible FROM proactive_subscriptions WHERE ticket_id=? "
                    "AND subscriber_id=? AND active=1",
                    (ticket["ticket_id"], actor_id),
                )
                return subscription is not None
        return True

    @staticmethod
    def _suggestion_context(
        repository: Any, decision: Mapping[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        evaluation = repository._one(
            "SELECT * FROM proactive_evals WHERE eval_id=?", (decision["eval_id"],)
        )
        if evaluation is None:
            return None
        trigger = repository._one(
            "SELECT * FROM proactive_triggers WHERE trigger_id=?",
            (evaluation["trigger_id"],),
        )
        return (evaluation, trigger) if trigger is not None else None

    def _suggestion_visible(
        self,
        context: tuple[dict[str, Any], dict[str, Any]],
        actor: Any,
    ) -> bool:
        _, trigger = context
        actor_id = _actor_id(actor)
        if not (isinstance(actor, Mapping) and actor.get("admin") is True):
            if trigger.get("actor_id") != actor_id:
                return False
        try:
            body = json.loads(trigger["body_json"])
        except (TypeError, ValueError):
            return False
        projects = self._projects(actor)
        roots = self._roots(actor)
        return not (
            (projects is not None and body.get("project_id") not in projects)
            or (roots is not None and body.get("root_frame_id") not in roots)
        )
