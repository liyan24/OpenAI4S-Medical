"""Opt-in composition root for proactive work-order execution."""

from __future__ import annotations

import dataclasses
import json
import threading
import time
import uuid
from typing import Any, Callable, Mapping

from openai4s.host.his import HisService
from openai4s.host.science import ScienceConnectorService
from openai4s.llm import chat
from openai4s.proactive.assessor import Assessor
from openai4s.proactive.assignments import AssignmentService, WorkerSlotAllocator
from openai4s.proactive.effects import EffectExecutor
from openai4s.proactive.engine import Command, ProactiveEngine
from openai4s.proactive.evals import EvalService
from openai4s.proactive.executor import ProactiveExecutor
from openai4s.proactive.intake import IntakeService
from openai4s.proactive.models import Mandate
from openai4s.proactive.policy import Gate
from openai4s.proactive.scheduler import SourceScheduler
from openai4s.proactive.service import ProactiveService
from openai4s.proactive.sources.data_quality import DataQualitySource
from openai4s.proactive.sources.his_increment import HisIncrementSource
from openai4s.proactive.sources.literature_watch import LiteratureWatchSource
from openai4s.security import scan_tool_result


class _RuntimeSourceContext:
    def __init__(
        self,
        cfg: Any,
        store_provider: Callable[[], Any],
        clock_ms: Callable[[], int],
    ) -> None:
        def secret(scope: str, name: str) -> str:
            store = store_provider()
            if not hasattr(store, "get_secret_setting"):
                return ""
            return store.get_secret_setting(name, scope=scope)

        self._his = HisService(config=lambda: cfg.his, secret=secret)
        flags = getattr(cfg, "roadmap_features", None)
        stage10 = bool(
            flags is not None and getattr(flags, "stage10_scientific_connectors", False)
        )
        self._science = ScienceConnectorService(stage10=stage10)
        self._clock_ms = clock_ms

    def his_query(self, spec: Mapping[str, Any]) -> Mapping[str, Any]:
        return self._his.query(dict(spec))

    def science_search(
        self, database: str, query: str, **kwargs: Any
    ) -> Mapping[str, Any]:
        return self._science.search(database, query, **kwargs)

    def screen(self, value: Any, source: str) -> Mapping[str, Any]:
        verdict = scan_tool_result(str(value), source=source, use_llm=False)
        return {
            "status": "flagged" if verdict.injected else "clean",
            "reason": verdict.reason,
        }

    def clock_ms(self) -> int:
        return int(self._clock_ms())


class ProactiveRuntime:
    def __init__(
        self,
        cfg: Any,
        runner: Any,
        *,
        store_provider: Callable[[], Any] | None = None,
        assessment_port: Callable[[str], Mapping[str, Any] | str] | None = None,
        source_context: Any = None,
        source_instances: Mapping[str, Any] | None = None,
        clock_ms: Callable[[], int] | None = None,
    ) -> None:
        self.cfg = cfg
        self.runner = runner
        self._store_provider = store_provider or (lambda: runner.store)
        self.enabled = bool(getattr(cfg.proactive, "enabled", False))
        self.engine: ProactiveEngine | None = None
        self.effects: EffectExecutor | None = None
        self.executor: ProactiveExecutor | None = None
        self.scheduler: SourceScheduler | None = None
        self._clock_ms = clock_ms or (lambda: int(time.time() * 1000))
        self._source_context = source_context
        self._source_instances = dict(source_instances or {})
        self._closed = False
        self._stop = threading.Event()
        self._worker: threading.Thread | None = None
        if not self.enabled:
            return
        store = self._store_provider()
        repository = store.proactive
        owner = f"proactive-{uuid.uuid4().hex[:12]}"
        allocator = WorkerSlotAllocator(cfg.proactive)
        self.executor = ProactiveExecutor(
            runner.run_message,
            self._store_provider,
            plan_service_factory=self._plan_service,
            assignment_service=AssignmentService(repository, allocator),
            owner_instance_id=owner,
            data_dir=cfg.data_dir,
        )
        self.effects = EffectExecutor(
            repository,
            owner_instance_id=owner,
            lease_ms=int(cfg.proactive.effect_lease_s) * 1000,
            base_backoff_s=int(cfg.proactive.effect_base_backoff_s),
            max_backoff_s=int(cfg.proactive.effect_max_backoff_s),
            claim_limit=int(cfg.proactive.effect_slots),
            paused=lambda: bool(cfg.proactive.paused),
        )
        self.effects.register("run_assignment", self.executor.handle_effect)
        for kind in (
            "deliver_report",
            "publish_attention",
            "notify_policy",
            "emit_projection",
        ):
            self.effects.register(kind, self._internal_projection)
        assessor = Assessor(
            assessment_port or self._assessment_port,
            provider=cfg.llm.provider,
            model=cfg.proactive.assessment_model or cfg.llm.model,
            timeout_s=int(cfg.proactive.assessment_timeout_s),
            max_tokens=int(cfg.proactive.assessment_max_tokens),
        )
        evals = EvalService(
            repository,
            Gate(cfg.proactive, repository),
            assessor,
            owner_instance_id=owner,
            max_assessment_attempts=int(
                getattr(cfg.proactive, "max_assessment_attempts", 3)
            ),
            auto_ticket_hook=self._auto_accept_ticket,
            clock_ms=self._clock_ms,
        )
        sources = self._configure_sources(repository)
        context = self._source_context or _RuntimeSourceContext(
            cfg, self._store_provider, self._clock_ms
        )
        self.scheduler = SourceScheduler(
            repository,
            sources,
            context,
            evals,
            cfg.proactive,
            intake=IntakeService(repository, clock_ms=self._clock_ms),
            clock_ms=self._clock_ms,
        )
        self.engine = ProactiveEngine(
            cfg.proactive,
            services={
                "evals": evals,
                "effects": self.effects,
                "sources": self.scheduler,
            },
            repository=repository,
            owner_instance_id=owner,
            clock_ms=self._clock_ms,
        )

    def _configure_sources(self, repository: Any) -> Mapping[str, Any]:
        raw = json.loads(self.cfg.proactive.source_config_json)
        builders = {
            "his_increment": HisIncrementSource,
            "literature_watch": LiteratureWatchSource,
            "data_quality": DataQualitySource,
        }
        intervals = {
            "his_increment": self.cfg.proactive.his_increment_interval_s,
            "literature_watch": self.cfg.proactive.literature_interval_s,
            "data_quality": self.cfg.proactive.data_quality_interval_s,
        }
        sources = {}
        for kind, builder in builders.items():
            values = raw.get(kind, {})
            if not isinstance(values, Mapping):
                raise ValueError(f"proactive source config {kind} must be an object")
            values = dict(values)
            name = str(values.pop("name", "default") or "default")
            enabled = bool(
                getattr(self.cfg.proactive, f"{kind}_enabled", False)
                and values.get("enabled", True) is True
            )
            values["enabled"] = enabled
            values.setdefault("interval_s", intervals[kind])
            existing = next(
                (row for row in repository.list_sources(kind) if row["name"] == name),
                None,
            )
            source_id = existing["source_id"] if existing is not None else f"src-{kind}"
            values["source_id"] = source_id
            source = self._source_instances.get(kind) or builder(values)
            repository.upsert_source(
                kind,
                name,
                source.validate_config(values),
                source_id=source_id,
                enabled=enabled,
                mode=str(values.get("mode", "shadow")),
                next_poll_at=existing["next_poll_at"] if existing else None,
            )
            sources[kind] = source
        return sources

    def _auto_accept_ticket(self, *, decision, gate, trigger, evaluation):
        """Create the aggregate-report Ticket for a matched auto_accept_rule.

        Narrow P4: the template is fixed (read-only HIS access, no plan or
        result review gate — the DeliveryInspector still enforces privacy,
        small cells and efficacy), and the Mandate records the policy rule as
        the authorizer rather than a person.
        """
        store = self._store_provider()
        repository = store.proactive
        scope = gate.scope
        rule_id = str(gate.rule_id)
        mandate = Mandate(
            decision["decision_id"],
            gate.policy_version_id,
            authorized_by=f"policy:{rule_id}",
            authorization_kind="policy_rule",
            authorization_ref=rule_id,
            strength=gate.strength.value,
            project_id=scope["project_id"],
            scope=scope,
            allowed_tools=("his_query",),
            allowed_sources=("his",),
            max_rows=1000,
            max_turns=32,
            max_cells=32,
            max_runtime_s=1800,
            require_plan=False,
            require_result_review=False,
        )
        root = store.new_frame(
            parent_id=None,
            project_id=scope["project_id"],
            kind="turn",
            name=trigger["title"],
            status="ready",
        )
        actor = trigger.get("actor_id") or (
            self.cfg.proactive.authorized_doctors[0]
            if self.cfg.proactive.authorized_doctors
            else "operator"
        )
        return repository.create_ticket_bundle(
            decision["decision_id"],
            mandate,
            root,
            trigger["title"],
            f"policy:{rule_id}",
            actor,
            worker_slot="auto",
        )

    def service(self) -> ProactiveService:
        return ProactiveService(
            self._store_provider,
            self.cfg.proactive,
            engine=self.engine,
            root_frame_factory=self._new_root_frame,
        )

    def recover(self) -> dict[str, int]:
        if self.engine is None:
            return {
                "evals_queued": 0,
                "evals_unavailable": 0,
                "assignments_interrupted": 0,
                "effects_requeued": 0,
                "effects_superseded": 0,
                "assignments_recovered": 0,
                "sources_due": 0,
            }
        counts = self.engine.recover()
        if not self._closed and (self._worker is None or not self._worker.is_alive()):
            self._worker = threading.Thread(
                target=self._run,
                name="proactive-runtime",
                daemon=True,
            )
            self._worker.start()
        return counts

    def close(self) -> bool:
        if self._closed:
            return True
        self._closed = True
        self._stop.set()
        worker = self._worker
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=5.0)
        closed = self.engine.close() if self.engine is not None else True
        if self.scheduler is not None:
            self.scheduler.close()
        return closed

    def _run(self) -> None:
        assert self.engine is not None
        while not self._stop.is_set():
            now_ms = int(self._clock_ms())
            if self.scheduler is not None:
                for row in self.scheduler.due_sources(now_ms):
                    try:
                        self.engine.submit(
                            Command(
                                "sources.poll_once",
                                {"source_id": row["source_id"], "now_ms": now_ms},
                            )
                        ).result()
                    except Exception:
                        continue
            for name in ("evals.run_once", "effects.run_once"):
                try:
                    self.engine.submit(Command(name, {"now_ms": now_ms})).result()
                except Exception:
                    break
            self._stop.wait(0.25)

    def _new_root_frame(self, title: str, project_id: str, actor_id: str) -> str:
        del actor_id
        return self._store_provider().new_frame(
            parent_id=None,
            project_id=project_id,
            kind="turn",
            name=title,
            status="ready",
        )

    def _plan_service(self, store: Any) -> Any:
        from openai4s.server.plans import PlanService

        return PlanService(
            store=store,
            emitter_for=self.runner.hub.emitter,
            run_message=self.runner.run_message,
        )

    def _assessment_port(self, prompt: str) -> Mapping[str, Any] | str:
        llm = self.cfg.llm
        if self.cfg.proactive.assessment_model:
            llm = dataclasses.replace(llm, model=self.cfg.proactive.assessment_model)
        llm = dataclasses.replace(
            llm,
            timeout_s=min(
                float(llm.timeout_s), float(self.cfg.proactive.assessment_timeout_s)
            ),
        )
        return chat(
            [{"role": "user", "content": prompt}],
            llm,
            max_tokens=int(self.cfg.proactive.assessment_max_tokens),
            tools=None,
        )

    @staticmethod
    def _internal_projection(effect: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "effect_id": effect["effect_id"],
            "kind": effect["kind"],
            "ticket_id": effect.get("ticket_id"),
            "assignment_id": effect.get("assignment_id"),
            "projected": "internal",
        }


__all__ = ["ProactiveRuntime"]
