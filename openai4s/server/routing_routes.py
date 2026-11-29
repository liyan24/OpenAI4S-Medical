"""REST adapters for model/expert catalogs and dynamic-routing graphs."""

from __future__ import annotations

import json
from typing import Any, Mapping

from openai4s.routing.classifier import RoutePlan, RoutingClassifier
from openai4s.routing.executor import RoutingExecutor
from openai4s.routing.registry import MODEL_OVERRIDES_SETTING, RoutingRegistry
from openai4s.server import contract
from openai4s.server.errors import GatewayError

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
ROUTES = contract.validate_routes((_CATALOG, _RUN, _GRAPH, _EXAMPLES, _MODEL_PATCH))


class RoutingConflictError(RuntimeError):
    pass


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
        registry = RoutingRegistry(settings=self.store)
        self.classifier = classifier or RoutingClassifier(
            registry,
            llm_config=getattr(getattr(runner, "cfg", None), "llm", None),
        )
        self.executor = executor or RoutingExecutor(runner=runner, store=self.store)

    def catalog(self) -> dict[str, Any]:
        return self.classifier.registry.catalog()

    def run(
        self,
        request: str,
        project_id: str = "default",
        *,
        owner_user_id: str | None = None,
    ) -> dict[str, Any]:
        request = str(request or "").strip()
        if not request:
            raise ValueError("request is required")
        if len(request) > 200_000:
            raise ValueError("request exceeds the 200000-character limit")
        project_id = str(project_id or "default")
        if project_id != "default" and self.store.get_project(project_id) is None:
            raise KeyError(project_id)
        plan = self.classifier.classify(request)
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
        if self.store.get_routing_graph(frame_id) is not None:
            raise RoutingConflictError("a routing graph already exists for this frame")
        graph = self.executor.execute(plan, frame_id, project_id)
        return graph.to_dict()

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
            plan = self.classifier.classify(request, use_llm_planner=False)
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
            runtime.classifier.registry = RoutingRegistry(settings=store)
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
