"""Human acceptance and Ticket lifecycle operations."""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any, Callable

from openai4s.proactive.models import (
    DecisionKind,
    EffectKind,
    Mandate,
    ProactiveError,
    canonical_json,
    new_id,
    scope_is_subset,
    sha256_hex,
)
from openai4s.proactive.policy import Gate, PolicyService, _actor_id


class TicketService:
    def __init__(
        self,
        repository: Any,
        gate: Gate,
        policies: PolicyService,
        *,
        config: Any = None,
        root_frame_factory: Callable[[str, str, str], Any] | None = None,
        clock_ms: Callable[[], int] | None = None,
    ):
        self._repository = repository
        self._gate = gate
        self._policies = policies
        self._config = config
        self._root_frame_factory = root_frame_factory
        self._clock_ms = clock_ms or (lambda: int(time.time() * 1000))

    def accept(
        self,
        decision_id: str,
        expected_policy_version: str,
        expected_trigger_sha256: str,
        mandate_ack: bool,
        actor: Any,
        idempotency_key: str,
    ) -> dict[str, Any]:
        actor_id = _actor_id(actor)
        if not actor_id:
            raise ProactiveError(
                "unauthorized_actor", "an authenticated actor is required"
            )
        if mandate_ack is not True:
            raise ProactiveError(
                "mandate_ack_required", "mandate_ack must be explicitly true"
            )
        self._key(idempotency_key)
        decision = self._repository.get_decision(decision_id)
        if decision is None:
            raise ProactiveError("not_found", f"decision not found: {decision_id}")
        if decision["kind"] != DecisionKind.ACCEPT.value:
            raise ProactiveError(
                "decision_not_accepted", "only an accept decision can be accepted"
            )
        if decision["policy_version_id"] != expected_policy_version:
            raise ProactiveError(
                "policy_version_conflict", "decision policy version has changed"
            )
        evaluation, trigger = self._decision_context(decision)
        if trigger["payload_sha256"] != expected_trigger_sha256:
            raise ProactiveError("trigger_conflict", "trigger content has changed")
        policy = self._policies.get_active()
        if policy["policy_version_id"] != expected_policy_version:
            raise ProactiveError(
                "policy_version_conflict", "active policy version has changed"
            )
        existing = self._repository._one(
            "SELECT * FROM proactive_tickets WHERE decision_id=?", (decision_id,)
        )
        if existing is not None:
            self._authorize_ticket(existing, actor_id)
            return existing
        source = self._repository.get_source(trigger["source_id"])
        if source is None:
            raise ProactiveError("source_not_found", "decision source no longer exists")
        principal = self._principal(actor, trigger)
        gate = self._gate.evaluate(
            trigger, source, policy, principal, int(self._clock_ms())
        )
        if not gate.allowed:
            raise ProactiveError(
                gate.reason_code, "Gate revalidation refused acceptance"
            )
        template = dict(gate.mandate_template)
        scope = dict(gate.scope)
        mandate = Mandate(
            decision_id=decision_id,
            policy_version_id=expected_policy_version,
            authorized_by=actor_id,
            authorization_kind="human",
            authorization_ref=idempotency_key,
            strength=gate.strength,
            project_id=scope["project_id"],
            scope=scope,
            allowed_tools=tuple(template.get("allowed_tools", ())),
            allowed_sources=tuple(template.get("allowed_sources", ())),
            max_rows=int(template.get("max_rows", 1000)),
            max_turns=min(
                int(template.get("max_turns", 16)),
                int(getattr(self._config, "max_assignment_turns", 64)),
            ),
            max_cells=int(template.get("max_cells", 8)),
            max_runtime_s=min(
                int(template.get("max_runtime_s", 1800)),
                int(getattr(self._config, "max_assignment_wall_time_s", 86_400)),
            ),
            aggregate_only=template.get("aggregate_only", True) is not False,
            small_cell_threshold=int(template.get("small_cell_threshold", 5)),
            require_plan=template.get("require_plan", True) is not False,
            require_result_review=template.get("require_result_review", True)
            is not False,
            created_at=int(self._clock_ms()),
        )
        root_frame_id = self._root_frame(trigger, actor_id)
        ticket = self._repository.create_ticket_bundle(
            decision_id,
            mandate,
            root_frame_id,
            trigger["title"],
            actor_id,
            actor_id,
            match={"policy_version_id": expected_policy_version},
            worker_slot="auto",
        )
        return ticket

    def stop(
        self,
        ticket_id: str,
        expected_revision: int,
        reason: str,
        idempotency_key: str,
        actor: Any = None,
    ) -> dict[str, Any]:
        if not isinstance(reason, str) or not reason.strip():
            raise ProactiveError("invalid_request", "stop reason is required")
        self._key(idempotency_key)
        ticket = self._ticket(ticket_id)
        if actor is not None:
            self._authorize_ticket(ticket, _actor_id(actor))
        if ticket["status"] == "ended":
            if ticket["phase"] == "stopped":
                return ticket
            raise ProactiveError("state_conflict", "an ended ticket cannot be stopped")
        return self._repository.stop_ticket(ticket_id, expected_revision)

    def resume(
        self,
        ticket_id: str,
        expected_revision: int,
        request: str | Mapping[str, Any],
        actor: Any,
        idempotency_key: str,
    ) -> dict[str, Any]:
        return self._continue(
            ticket_id,
            request,
            actor,
            idempotency_key,
            kind="resume",
            expected_revision=expected_revision,
        )

    def followup(
        self,
        ticket_id: str,
        request: str | Mapping[str, Any],
        actor: Any,
        idempotency_key: str,
    ) -> dict[str, Any]:
        return self._continue(
            ticket_id, request, actor, idempotency_key, kind="followup"
        )

    def _continue(
        self,
        ticket_id: str,
        request: str | Mapping[str, Any],
        actor: Any,
        idempotency_key: str,
        *,
        kind: str,
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        actor_id = _actor_id(actor)
        self._key(idempotency_key)
        ticket = self._ticket(ticket_id)
        subscription = self._authorize_ticket(ticket, actor_id)
        import json

        mandate = self._repository._one(
            "SELECT * FROM proactive_mandates WHERE mandate_id=?",
            (ticket["mandate_id"],),
        )
        original_scope = json.loads(mandate["scope_json"])
        (
            requested_scope,
            request_json,
            scope_digest,
        ) = self._request_details(request, original_scope, kind)
        existing_input = self._repository._one(
            "SELECT * FROM proactive_inputs WHERE actor_id=? AND client_request_id=?",
            (actor_id, idempotency_key),
        )
        if existing_input is not None:
            self._check_input_replay(
                existing_input, ticket_id, request_json, scope_digest, kind
            )
            existing = self._repository._one(
                "SELECT * FROM proactive_assignments WHERE input_id=?",
                (existing_input["input_id"],),
            )
            if existing is not None:
                return {"ticket": ticket, "assignment": existing}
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
        if requested_scope is not None:
            if not isinstance(requested_scope, Mapping) or not scope_is_subset(
                requested_scope, original_scope
            ):
                raise ProactiveError(
                    "scope_expansion",
                    f"{kind} cannot expand the original mandate scope",
                )
        if subscription["project_id"] != ticket["project_id"]:
            raise ProactiveError(
                "scope_denied", "subscription project does not match ticket"
            )
        assignment = self._input_assignment(
            ticket,
            subscription,
            f"{kind}:{ticket_id}:{idempotency_key}",
            idempotency_key,
            actor_id,
            request_json,
            scope_digest,
            kind,
        )
        return {"ticket": self._ticket(ticket_id), "assignment": assignment}

    @staticmethod
    def _request_details(
        request: str | Mapping[str, Any],
        original_scope: Mapping[str, Any],
        kind: str,
    ) -> tuple[Any, str, str]:
        if isinstance(request, str):
            if not request.strip():
                raise ProactiveError("invalid_request", f"{kind} request is required")
            request_body: dict[str, Any] = {"request": request}
            requested_scope = None
        elif isinstance(request, Mapping):
            if (
                not isinstance(request.get("request"), str)
                or not request["request"].strip()
            ):
                raise ProactiveError(
                    "invalid_request", f"{kind} request text is required"
                )
            request_body = dict(request)
            requested_scope = request.get("desired_scope")
        else:
            raise ProactiveError(
                "invalid_request", f"{kind} request must be text or an object"
            )
        effective_scope = requested_scope or original_scope
        try:
            request_json = canonical_json(request_body)
        except (TypeError, ValueError) as error:
            raise ProactiveError(
                "invalid_request", f"{kind} request is not JSON serializable"
            ) from error
        if len(request_json) > 32_000:
            raise ProactiveError(
                "invalid_request", f"{kind} request exceeds the size limit"
            )
        scope_digest = sha256_hex(canonical_json(effective_scope))
        return requested_scope, request_json, scope_digest

    @staticmethod
    def _check_input_replay(
        existing_input: Mapping[str, Any],
        ticket_id: str,
        request_json: str,
        scope_digest: str,
        kind: str,
    ) -> None:
        if (
            existing_input["ticket_id"] != ticket_id
            or existing_input["body_json"] != request_json
            or existing_input["scope_sha256"] != scope_digest
        ):
            raise ProactiveError(
                "idempotency_conflict", f"{kind} key has different content"
            )

    def _input_assignment(
        self,
        ticket: Mapping[str, Any],
        subscription: Mapping[str, Any],
        key: str,
        client_request_id: str,
        actor_id: str,
        request_json: str,
        scope_digest: str,
        kind: str,
    ) -> dict[str, Any]:
        repository = self._repository
        now = int(self._clock_ms())
        with repository._lock, repository._transaction():
            current = repository._require(
                "proactive_tickets", "ticket_id", ticket["ticket_id"]
            )
            if current["revision"] != ticket["revision"]:
                raise ProactiveError(
                    "revision_conflict" if kind == "resume" else "state_conflict",
                    f"ticket changed before {kind}",
                )
            if kind == "resume" and current["status"] != "ended":
                raise ProactiveError(
                    "revision_conflict", "ticket changed before resume"
                )
            if kind == "followup" and (
                current["status"] != "open"
                or current["phase"] not in ("waiting", "blocked")
            ):
                raise ProactiveError(
                    "state_conflict", "ticket changed before follow-up"
                )
            existing_input = repository._one(
                "SELECT * FROM proactive_inputs WHERE actor_id=? AND client_request_id=?",
                (actor_id, client_request_id),
            )
            if existing_input is not None:
                self._check_input_replay(
                    existing_input,
                    ticket["ticket_id"],
                    request_json,
                    scope_digest,
                    kind,
                )
                if existing_input["assignment_id"]:
                    return repository._require(
                        "proactive_assignments",
                        "assignment_id",
                        existing_input["assignment_id"],
                    )
                raise ProactiveError(
                    "state_conflict", "input has no Assignment route result"
                )
            row = repository._one(
                "SELECT COALESCE(MAX(ticket_seq),0)+1 AS seq FROM proactive_assignments WHERE ticket_id=?",
                (ticket["ticket_id"],),
            )
            seq = int(row["seq"])
            assignment_id = new_id("asg")
            input_id = new_id("inp")
            repository._conn.execute(
                "INSERT INTO proactive_inputs(input_id,ticket_id,subscription_id,root_frame_id,"
                "actor_id,client_request_id,kind,body_json,scope_sha256,status,assignment_id,"
                "created_at) VALUES(?,?,?,?,?,?,?,?,?,'queued',?,?)",
                (
                    input_id,
                    ticket["ticket_id"],
                    subscription["subscription_id"],
                    ticket["root_frame_id"],
                    actor_id,
                    client_request_id,
                    kind,
                    request_json,
                    scope_digest,
                    assignment_id,
                    now,
                ),
            )
            repository._insert_assignment_locked(
                ticket["ticket_id"],
                assignment_id,
                seq,
                "human",
                key,
                None,
                input_id,
                None,
                now,
            )
            repository._insert_effect_locked(
                EffectKind.RUN_ASSIGNMENT.value,
                f"run_assignment:{assignment_id}:{seq}",
                {
                    "assignment_id": assignment_id,
                    "ticket_seq": seq,
                    "input_id": input_id,
                },
                ticket["ticket_id"],
                assignment_id,
                8,
                now,
                now,
            )
            if kind == "resume":
                result = repository._conn.execute(
                    "UPDATE proactive_tickets SET status='open',phase='queued',end_reason=NULL,"
                    "current_assignment_id=?,ended_at=NULL,resume_count=resume_count+1,"
                    "revision=revision+1,updated_at=? WHERE ticket_id=? AND status='ended' "
                    "AND revision=?",
                    (assignment_id, now, ticket["ticket_id"], ticket["revision"]),
                )
            else:
                result = repository._conn.execute(
                    "UPDATE proactive_tickets SET phase='queued',current_assignment_id=?,"
                    "revision=revision+1,updated_at=? WHERE ticket_id=? AND status='open' "
                    "AND phase IN ('waiting','blocked') AND revision=?",
                    (assignment_id, now, ticket["ticket_id"], ticket["revision"]),
                )
            if result.rowcount != 1:
                raise ProactiveError(
                    "revision_conflict" if kind == "resume" else "state_conflict",
                    f"ticket changed before {kind}",
                )
            return repository._require(
                "proactive_assignments", "assignment_id", assignment_id
            )

    def _decision_context(
        self, decision: Mapping[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        evaluation = self._repository._one(
            "SELECT * FROM proactive_evals WHERE eval_id=?", (decision["eval_id"],)
        )
        if evaluation is None:
            raise ProactiveError("not_found", "decision context is incomplete")
        trigger = self._repository._one(
            "SELECT * FROM proactive_triggers WHERE trigger_id=?",
            (evaluation["trigger_id"],),
        )
        if trigger is None:
            raise ProactiveError("not_found", "decision context is incomplete")
        return evaluation, trigger

    def _root_frame(self, trigger: Mapping[str, Any], actor_id: str) -> str:
        import json

        body = json.loads(trigger["body_json"])
        root = body.get("root_frame_id")
        if root:
            return str(root)
        if self._root_frame_factory is None:
            raise ProactiveError(
                "root_frame_required",
                "a root frame factory is required for a new conversation",
            )
        created = self._root_frame_factory(
            trigger["title"], body["project_id"], actor_id
        )
        if isinstance(created, Mapping):
            created = created.get("frame_id", created.get("id"))
        if not isinstance(created, str) or not created.strip():
            raise ProactiveError(
                "root_frame_required", "root frame factory returned no frame"
            )
        return created

    def _ticket(self, ticket_id: str) -> dict[str, Any]:
        ticket = self._repository.get_ticket(ticket_id)
        if ticket is None:
            raise ProactiveError("not_found", f"ticket not found: {ticket_id}")
        return ticket

    def _authorize_ticket(
        self, ticket: Mapping[str, Any], actor_id: str
    ) -> dict[str, Any]:
        subscription = self._repository._one(
            "SELECT * FROM proactive_subscriptions WHERE ticket_id=? AND subscriber_id=? "
            "AND active=1 AND project_id=?",
            (ticket["ticket_id"], actor_id, ticket["project_id"]),
        )
        if subscription is None:
            raise ProactiveError(
                "unauthorized_actor", "actor is not the ticket subscriber"
            )
        return subscription

    @staticmethod
    def _principal(actor: Any, trigger: Mapping[str, Any]) -> Any:
        if isinstance(actor, Mapping):
            value = dict(actor)
            value.setdefault("actor_id", trigger.get("actor_id"))
            return value
        return actor

    @staticmethod
    def _key(value: str) -> None:
        if not isinstance(value, str) or not value.strip() or len(value) > 128:
            raise ProactiveError(
                "invalid_idempotency_key", "idempotency_key is invalid"
            )


def decision_trigger_digest(trigger: Mapping[str, Any]) -> str:
    return sha256_hex(canonical_json(trigger))
