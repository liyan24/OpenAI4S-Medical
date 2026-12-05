"""REST adapters for model/expert catalogs and dynamic-routing graphs."""

from __future__ import annotations

import json
from typing import Any, Mapping

from openai4s.observability import correlation_id
from openai4s.routing.classifier import ExpertStep, RoutePlan, RoutingClassifier
from openai4s.routing.deployments import resolve_deployment
from openai4s.routing.executor import RoutingExecutor
from openai4s.routing.planner import DefaultPlanner
from openai4s.routing.policy import RoutingPolicy
from openai4s.routing.registry import (
    MODEL_OVERRIDES_SETTING,
    ROUTING_CONFIG_SETTING,
    RoutingRegistry,
    validate_planner_config,
)
from openai4s.server import contract
from openai4s.server.errors import INTERNAL_ERROR_MESSAGE, GatewayError

_CATALOG = contract.RouteSpec(
    "routing.catalog", "GET", r"/routing/catalog", mutates=False
)
_RUN = contract.RouteSpec("routing.run", "POST", r"/routing/run", mutates=True)
_GRAPH = contract.RouteSpec(
    "routing.graph", "GET", r"/routing/graph/([^/]+)", mutates=False
)
_EXAMPLES = contract.RouteSpec(
    "routing.examples", "GET", r"/routing/examples", mutates=False
)
_MODEL_PATCH = contract.RouteSpec(
    "routing.catalog.model", "PATCH", r"/routing/catalog/models/(.+)", mutates=True
)
_CONFIG = contract.RouteSpec("routing.config", "PUT", r"/routing/config", mutates=True)
ROUTES = contract.validate_routes(
    (_CATALOG, _RUN, _GRAPH, _EXAMPLES, _MODEL_PATCH, _CONFIG)
)


class RoutingConflictError(RuntimeError):
    pass


def _execution_policy(value: Any) -> str:
    policy = str(value or "planner")
    if policy not in {"planner", "production", "adaptive"}:
        raise ValueError("policy must be planner, production or adaptive")
    return policy


def should_route_request(request: str) -> bool:
    scores = RoutingClassifier(RoutingRegistry(environ={})).keyword_scores(request)
    if scores["data_analysis"] and (
        scores["visualization"] or scores["writing"] or scores["literature"]
    ):
        return True
    return bool(scores["literature"] and scores["writing"])


class RoutingRuntime:
    def __init__(
        self,
        runner: Any,
        *,
        store: Any = None,
        classifier: Any = None,
        executor: Any = None,
    ) -> None:
        self.runner = runner
        self.store = store or runner.store
        registry = self._new_registry()
        self.classifier = classifier or RoutingClassifier(
            registry,
            llm_config=getattr(getattr(runner, "cfg", None), "llm", None),
        )
        raw_limits = self.store.get_setting("routing.resource_limits", "{}")
        try:
            resource_limits = json.loads(raw_limits)
        except (TypeError, ValueError):
            resource_limits = {}
        if not isinstance(resource_limits, Mapping):
            resource_limits = {}
        self.executor = executor or RoutingExecutor(
            runner=runner, store=self.store, resource_limits=resource_limits
        )
        self.shadow_policy = RoutingPolicy(self.classifier, store=self.store)
        self._refresh_planner()

    def _new_registry(self) -> RoutingRegistry:
        loader = getattr(self.runner, "skills", None)
        catalog = getattr(loader, "catalog", None)
        list_agents = getattr(self.store, "list_agents", None)
        list_models = getattr(self.store, "list_model_profiles", None)
        return RoutingRegistry(
            settings=self.store,
            model_profiles=list(list_models()) if callable(list_models) else [],
            specialists=(
                list(list_agents(include_disabled=False))
                if callable(list_agents)
                else []
            ),
            skills=list(catalog()) if callable(catalog) else None,
        )

    def _refresh_planner(self) -> None:
        cfg = getattr(getattr(self.runner, "cfg", None), "llm", None)
        list_models = getattr(self.store, "list_model_profiles", None)
        profiles = list(list_models()) if callable(list_models) else []
        active_id = str(self.store.get_setting("active_model_profile") or "")
        default_model = active_id or str(getattr(cfg, "model", "") or "k3")
        deployment = resolve_deployment(
            default_model,
            profiles,
            active_profile_id=active_id,
            default_provider=str(getattr(cfg, "provider", "") or ""),
            default_model=str(getattr(cfg, "model", "") or default_model),
        )
        self.planner = DefaultPlanner(
            self.classifier.registry,
            llm_config=cfg,
            default_model=default_model,
            deployment=deployment,
        )
        self.executor.planner = self.planner

    def save_config(self, value: Mapping[str, Any]) -> dict[str, Any]:
        clean = validate_planner_config(self.classifier.registry, value)
        self.store.set_setting(
            ROUTING_CONFIG_SETTING, json.dumps(clean, ensure_ascii=False)
        )
        registry = self._new_registry()
        self.classifier.registry = registry
        self.shadow_policy.registry = registry
        self.shadow_policy.classifier = self.classifier
        self._refresh_planner()
        return self.catalog()

    def catalog(self) -> dict[str, Any]:
        return self.classifier.registry.catalog()

    def shadow(self, request: str) -> dict[str, Any]:
        production = self.classifier.classify(request, schedule="auto")
        evaluation = self.shadow_policy.evaluate(production)
        return {"evaluation": evaluation.to_dict(), "plan": evaluation.plan.to_dict()}

    def run(
        self,
        request: str,
        project_id: str = "default",
        *,
        owner_user_id: str | None = None,
        policy: str = "planner",
    ) -> dict[str, Any]:
        request = str(request or "").strip()
        if not request:
            raise ValueError("request is required")
        if len(request) > 200_000:
            raise ValueError("request exceeds the 200000-character limit")
        project_id = str(project_id or "default")
        if project_id != "default" and self.store.get_project(project_id) is None:
            raise KeyError(project_id)
        policy = _execution_policy(policy)
        plan = (
            self.planner.plan(request)
            if policy == "planner"
            else self.classifier.classify(request, schedule="auto")
        )
        creator = getattr(self.runner, "create_session", None)
        if project_id != "default" and callable(creator):
            frame_id = creator(
                project_id,
                model=plan.model,
                owner_user_id=owner_user_id,
            )
        else:
            frame_id = self.store.new_frame(
                kind="turn",
                project_id=project_id,
                name=request[:80],
                model=plan.model,
                status="ready",
            )
        return self.execute_existing(
            request, frame_id, project_id, plan=plan, policy=policy
        ).to_dict()

    def execute_existing(
        self,
        request: str,
        frame_id: str,
        project_id: str = "default",
        *,
        plan: RoutePlan | None = None,
        event_sink: Any = None,
        policy: str = "planner",
    ):
        policy = _execution_policy(policy)
        if self.store.get_routing_graph(frame_id) is not None:
            raise RoutingConflictError("a routing graph already exists for this frame")
        plan = plan or (
            self.planner.plan(request)
            if policy == "planner"
            else self.classifier.classify(request, schedule="auto")
        )
        execution_plan = plan
        if policy != "planner":
            evaluation = self.shadow_policy.evaluate(plan)
            recorder = getattr(self.executor, "record_shadow_decision", None)
            if callable(recorder):
                recorder(frame_id, evaluation.plan, evaluation.to_dict())
            execution_plan = evaluation.plan if policy == "adaptive" else plan
        graph = self.executor.execute(
            execution_plan, frame_id, project_id, event_sink=event_sink
        )
        graph.scheduling["execution_policy"] = policy
        persister = getattr(self.executor, "_persist", None)
        if callable(persister):
            persister(graph)
        return graph

    def run_message(
        self,
        request: str,
        frame_id: str,
        project_id: str,
        *,
        policy: str = "planner",
    ) -> dict[str, Any]:
        """Run a first-turn plan while preserving ordinary conversation history."""

        state = self.runner._state(frame_id, project_id)
        self.runner._seed_messages(state)
        self.store.add_message(
            root_frame_id=frame_id,
            branch_id=state.branch_id,
            role="user",
            content=request,
            frame_id=frame_id,
        )
        state.messages.append({"role": "user", "content": request})
        emit = self.runner.hub.emitter(frame_id)
        labels = {
            "cohort-analyst": "数据分析",
            "viz-expert": "图表生成",
            "paper-writer": "论文写作",
            "evidence-retriever": "文献检索",
            "result-synthesizer": "结果融合",
            "logic-validator": "逻辑校验",
        }
        children: set[str] = set()

        def project_child_event(child_id: str, event: dict) -> None:
            if child_id not in children:
                return
            kind = str(event.get("type") or "")
            if not (
                kind in {"text_chunk", "artifact_created", "step", "step_update"}
                or kind.startswith("notebook_")
            ):
                return
            if child_id == frame_id:
                event.setdefault("routing_source_frame_id", child_id)
                return
            if event.get("routing_source_frame_id"):
                return
            projected = {
                **event,
                "frame_id": frame_id,
                "root_frame_id": frame_id,
                "routing_source_frame_id": child_id,
            }
            artifact = event.get("artifact")
            if isinstance(artifact, Mapping):
                projected["artifact"] = {**artifact, "root_frame_id": frame_id}
            emit(projected)

        def stream_event(event: Mapping[str, Any]) -> None:
            kind = event.get("type")
            if kind == "plan":
                chunk = f"默认 Planner 已生成 {event['step_count']} 个有序步骤。\n"
            elif kind == "plan_updated":
                chunk = f"Planner 已更新任务网络：{event.get('reason') or '计划修订'}；当前共 {event['step_count']} 个步骤。\n"
            else:
                step = event.get("step")
                if not isinstance(step, ExpertStep):
                    return
                label = labels.get(step.expert, step.expert)
                if kind == "step_started":
                    child_id = str(event.get("frame_id") or "")
                    if child_id:
                        children.add(child_id)
                    chunk = (
                        f"\n正在执行步骤 {event['step_index']}：{label}，"
                        f"调用模型 {step.model}。\n"
                    )
                elif kind == "step_finished":
                    actual_model = str(event.get("actual_model") or step.model)
                    lines = [
                        f"### {label}",
                        f"目标：{step.objective or '完成当前专家步骤'}",
                        f"实际模型：{actual_model}",
                    ]
                    if event.get("fallback"):
                        lines.append(
                            f"原模型 {step.model} 因 no_progress 未能完成，已由 {actual_model} 降级收尾。"
                        )
                    if event.get("status") == "done":
                        lines.append(f"已完成，确认 {event['artifact_count']} 个产物。")
                    else:
                        lines.append("未完成；后续依赖步骤已按依赖关系处理。")
                    for artifact in event.get("artifacts") or []:
                        url = str(artifact.get("artifact_url") or "")
                        filename = str(
                            artifact.get("filename")
                            or artifact.get("label")
                            or artifact.get("version_id")
                            or "Artifact"
                        )
                        if not url:
                            continue
                        content_type = str(artifact.get("content_type") or "")
                        if content_type.startswith(
                            "image/"
                        ) or filename.casefold().endswith(
                            (".png", ".jpg", ".jpeg", ".svg", ".gif", ".webp")
                        ):
                            lines.append(f"![{filename}]({url})")
                        else:
                            lines.append(f"- [{filename}]({url})")
                    chunk = "\n\n".join(lines) + "\n"
                    self.store.add_message(
                        root_frame_id=frame_id,
                        branch_id=state.branch_id,
                        role="assistant",
                        content=chunk,
                        frame_id=frame_id,
                        metadata={
                            "routing_step": True,
                            "step_id": step.step_id,
                            "model_id": actual_model,
                            "fallback": bool(event.get("fallback")),
                        },
                    )
                    state.messages.append({"role": "assistant", "content": chunk})
                else:
                    return
            emit(
                {
                    "type": "text_chunk",
                    "frame_id": frame_id,
                    "block_type": "text",
                    "chunk": chunk,
                }
            )

        add_observer = getattr(self.runner.hub, "add_event_observer", None)
        remove_observer = getattr(self.runner.hub, "remove_event_observer", None)
        if callable(add_observer):
            add_observer(project_child_event)
        try:
            graph = self.execute_existing(
                request, frame_id, project_id, event_sink=stream_event, policy=policy
            )
        finally:
            if callable(remove_observer):
                remove_observer(project_child_event)
        value = graph.to_dict()
        artifacts = [
            node
            for node in graph.nodes
            if node.get("kind") == "artifact"
            and node.get("status") == "done"
            and node.get("artifact_url")
            and node.get("expert_id")
            in {"paper-writer", "result-synthesizer", "logic-validator"}
        ]
        if not artifacts:
            artifacts = [
                node
                for node in graph.nodes
                if node.get("kind") == "artifact"
                and node.get("status") == "done"
                and node.get("artifact_url")
            ]
        completed = graph.status == "done"
        failure_code = str(graph.validation.get("failure_code") or "internal_error")
        failure_message = str(
            graph.validation.get("failure_message") or INTERNAL_ERROR_MESSAGE
        )
        policy_label = {
            "planner": "Planner ",
            "adaptive": "自适应",
            "production": "兼容",
        }.get(str(graph.scheduling.get("execution_policy") or ""), "")
        execution_label = policy_label + (
            "DAG" if graph.scheduling.get("mode") == "dag" else "顺序"
        )
        summary = (
            f"已完成多层门控路由与{execution_label}任务执行。以下为可下载的精确版本产物："
            if completed
            else f"{failure_message}；{execution_label}执行未完成。失败和跳过原因已安全地记录在任务网络中。已确认的中间产物如下："
        )
        summary += "\n\n" + "\n".join(
            f"- [{node.get('label') or node.get('filename') or node['id']}]({node['artifact_url']})"
            for node in artifacts
        )
        self.store.add_message(
            root_frame_id=frame_id,
            branch_id=state.branch_id,
            role="assistant",
            content=summary,
            frame_id=frame_id,
            metadata={
                "routing_graph": True,
                "artifact_count": len(artifacts),
                **(
                    {}
                    if completed
                    else {
                        "failure": {
                            "request_id": correlation_id(),
                            "code": failure_code,
                            **(
                                {"output_committed": True}
                                if graph.validation.get("output_committed") is True
                                else {}
                            ),
                        }
                    }
                ),
            },
        )
        state.messages.append({"role": "assistant", "content": summary})
        status = "completed" if completed else "failed"
        self.store.update_frame(frame_id, status="done" if completed else "failed")
        emit = self.runner.hub.emitter(frame_id)
        emit(
            {
                "type": "text_chunk",
                "frame_id": frame_id,
                "block_type": "text",
                "chunk": summary,
            }
        )
        emit(
            {
                "type": "frame_update",
                "frame_id": frame_id,
                "status": status,
                **(
                    {}
                    if completed
                    else {
                        "request_id": correlation_id(),
                        "code": failure_code,
                        "error": failure_message,
                    }
                ),
                **(
                    {"output_committed": True}
                    if graph.validation.get("output_committed") is True
                    else {}
                ),
            }
        )
        return {
            "status": status,
            "frame_id": frame_id,
            "graph": value,
            "artifacts": artifacts,
            "error": None if completed else failure_message,
            "code": None if completed else failure_code,
            "request_id": None if completed else correlation_id(),
            **(
                {"output_committed": True}
                if graph.validation.get("output_committed") is True
                else {}
            ),
        }

    def graph(self, frame_id: str) -> dict[str, Any]:
        graph = self.store.get_routing_graph(frame_id)
        if graph is None:
            raise KeyError(frame_id)
        return graph

    def examples(self) -> dict[str, Any]:
        examples = []
        requests = (
            (
                "cohort",
                "Build a patient cohort with inclusion and exclusion criteria and a CONSORT report.",
            ),
            (
                "visualization",
                "Create a forest plot and statistical chart for the trial results.",
            ),
            (
                "paper",
                "Write an IMRaD manuscript draft and check citations.",
            ),
            (
                "compound-network-paper",
                "构建乳腺科用药共现网络，用社会网络分析找关键节点和关键边并撰写论文",
            ),
        )
        for name, request in requests:
            plan = self.classifier.classify(
                request, use_llm_planner=False, schedule="dag"
            )
            examples.append(
                {
                    "id": name,
                    "title": name,
                    "request": request,
                    "plan": plan.to_dict(),
                    "graph": plan.to_graph(frame_id=f"example-{name}"),
                }
            )
        return {"examples": examples}


def handle(self: Any, method: str, sub: str, q: dict, store: Any, runner: Any) -> bool:
    del q
    path = sub.split("?")[0]
    if not path.startswith("/routing/"):
        return False
    runtime = getattr(runner, "routing_runtime", None)
    if runtime is None:
        runtime = RoutingRuntime(runner, store=store)
        runner.routing_runtime = runtime
    try:
        if _CONFIG.match(method, path) is not None:
            body = self._body()
            if not isinstance(body, Mapping):
                raise GatewayError(
                    400, "request body must be an object", "invalid_request"
                )
            self._json(runtime.save_config(body))
            return True
        if _CATALOG.match(method, path) is not None:
            self._json(runtime.catalog())
            return True
        if (match := _MODEL_PATCH.match(method, path)) is not None:
            body = self._body()
            if not isinstance(body, Mapping):
                raise GatewayError(
                    400, "request body must be an object", "invalid_request"
                )
            model_id = match.group(1)
            description = body.get("description")
            if not isinstance(description, str) or not description.strip():
                raise GatewayError(400, "description is required", "invalid_request")
            raw = store.get_setting(MODEL_OVERRIDES_SETTING) or "{}"
            try:
                overrides = json.loads(raw)
            except ValueError:
                overrides = {}
            if not isinstance(overrides, dict):
                overrides = {}
            overrides[model_id] = {
                **(overrides.get(model_id) or {}),
                "description": description.strip(),
            }
            store.set_setting(
                MODEL_OVERRIDES_SETTING,
                json.dumps(overrides, ensure_ascii=False),
            )
            runtime.classifier.registry = runtime._new_registry()
            runtime.shadow_policy.registry = runtime.classifier.registry
            runtime._refresh_planner()
            self._json(runtime.catalog())
            return True
        if _EXAMPLES.match(method, path) is not None:
            self._json(runtime.examples())
            return True
        if (match := _GRAPH.match(method, path)) is not None:
            frame_id = match.group(1)
            _authorize_graph_read(self, store, frame_id)
            self._json(runtime.graph(frame_id))
            return True
        if _RUN.match(method, path) is not None:
            body = self._body()
            if not isinstance(body, Mapping):
                raise GatewayError(
                    400, "request body must be an object", "invalid_request"
                )
            request = body.get("request")
            if not isinstance(request, str) or not request.strip():
                raise GatewayError(400, "request is required", "invalid_request")
            project_id = body.get("project_id", "default")
            if not isinstance(project_id, str):
                raise GatewayError(
                    400, "project_id must be a string", "invalid_request"
                )
            identity = getattr(self, "_team_identity", None)
            graph = runtime.run(
                request,
                project_id,
                owner_user_id=str(identity.user_id) if identity is not None else None,
                policy=body.get("policy", "planner"),
            )
            self._json(graph)
            return True
    except GatewayError:
        raise
    except ValueError as error:
        raise GatewayError(400, str(error), "invalid_request") from error
    except KeyError as error:
        raise GatewayError(
            404, "routing graph or project not found", "routing_not_found"
        ) from error
    except RoutingConflictError as error:
        raise GatewayError(409, str(error), "routing_conflict") from error
    except Exception as error:  # noqa: BLE001 - public error remains generic
        raise GatewayError(500, "routing execution failed", "routing_failed") from error
    return False


def _authorize_graph_read(handler: Any, store: Any, frame_id: str) -> None:
    identity = getattr(handler, "_team_identity", None)
    if identity is None:
        return
    user = handler._team_identity_dict()
    if not store.team.session_replayable_by(frame_id, user):
        raise GatewayError(404, "routing graph not found", "routing_not_found")


__all__ = ["ROUTES", "RoutePlan", "RoutingConflictError", "RoutingRuntime", "handle"]
