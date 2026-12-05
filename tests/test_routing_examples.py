from __future__ import annotations

import pytest

from openai4s.routing.executor import RoutingExecutor
from openai4s.server.errors import GatewayError
from openai4s.server.routing_routes import RoutingRuntime, handle

pytestmark = pytest.mark.stubbed_backend


class _Store:
    def __init__(self):
        self.settings = {}

    def get_setting(self, key, default=None):
        return getattr(self, "settings", {}).get(key, default)

    def set_setting(self, key, value):
        self.settings[key] = value


class _Runner:
    store = _Store()
    cfg = None

    def run_message(self, *args, **kwargs):
        raise AssertionError("examples must not execute a model turn")


def test_examples_demonstrate_dynamic_expert_and_model_selection():
    runtime = RoutingRuntime(_Runner())

    payload = runtime.examples()
    examples = payload["examples"]

    assert len(examples) == 4
    assert [example["plan"]["expert"] for example in examples[:3]] == [
        "cohort-analyst",
        "viz-expert",
        "paper-writer",
    ]
    assert [example["plan"]["model"] for example in examples[:3]] == [
        "k3",
        "azure/mai-image-2.7-flash",
        "deepseek/deepseek-v4.1-flash",
    ]
    compound = examples[-1]
    assert compound["id"] == "compound-network-paper"
    assert [step["expert"] for step in compound["plan"]["steps"]] == [
        "cohort-analyst",
        "viz-expert",
        "evidence-steward",
        "paper-writer",
        "logic-validator",
        "paper-writer",
        "logic-validator",
        "paper-writer",
        "logic-validator",
    ]
    assert compound["plan"]["steps"][2]["role"] == "evidence"
    assert compound["plan"]["steps"][3]["role"] == "fusion"
    assert compound["plan"]["steps"][4]["role"] == "validation"
    assert compound["graph"]["nodes"][4]["model_id"] == "k3"
    for example in examples:
        assert example["plan"]["steps"]
        assert example["graph"]["route"] == example["plan"]
        assert example["graph"]["frame_id"].startswith("example-")
        expert_nodes = [
            node for node in example["graph"]["nodes"] if node["kind"] == "expert"
        ]
        assert expert_nodes[0]["label"] == example["plan"]["expert"]
        assert any(
            node["kind"] == "model" and node.get("model_id") == example["plan"]["model"]
            for node in example["graph"]["nodes"]
        )


def test_rest_run_graph_catalog_and_error_mapping():
    class Store(_Store):
        def __init__(self):
            self.graphs = {}
            self.settings = {}

        def get_project(self, project_id):
            return {"project_id": project_id}

        def new_frame(self, **kwargs):
            return "frame-routing"

        def save_routing_graph(self, graph):
            self.graphs[graph["frame_id"]] = graph
            return graph

        def get_routing_graph(self, frame_id):
            return self.graphs.get(frame_id)

    class Runner:
        cfg = None

        def __init__(self, store):
            self.store = store
            self.models = []

        def create_session(self, project_id, **kwargs):
            return "frame-routing"

        def run_message(self, *args, **kwargs):
            self.models.append(kwargs["model"])
            return {"status": "completed", "artifact_refs": ["version-1"]}

    class Handler:
        _team_identity = None

        def __init__(self, body):
            self.body = body
            self.responses = []

        def _body(self):
            return self.body

        def _json(self, value, status=200):
            self.responses.append((status, value))

    store = Store()
    runner = Runner(store)
    runtime = RoutingRuntime(
        runner,
        executor=RoutingExecutor(runner.run_message, store),
    )
    runner.routing_runtime = runtime

    created = Handler({"request": "Create a statistical chart"})
    assert handle(created, "POST", "/routing/run", {}, store, runner) is True
    status, graph = created.responses[0]
    assert status == 200
    assert graph["status"] == "done"
    assert runner.models == ["k3"]
    assert graph["route"]["steps"][0]["execution_channel"] == "python_r"

    read = Handler({})
    assert handle(read, "GET", "/routing/graph/frame-routing", {}, store, runner)
    assert read.responses[0][1]["frame_id"] == "frame-routing"

    catalog = Handler({})
    assert handle(catalog, "GET", "/routing/catalog", {}, store, runner)
    patched = Handler({"description": "擅长队列分析与统计作图"})
    assert handle(patched, "PATCH", "/routing/catalog/models/k3", {}, store, runner)
    updated = runtime.catalog()
    assert (
        next(model for model in updated["models"] if model["id"] == "k3")["description"]
        == "擅长队列分析与统计作图"
    )
    assert updated["specialists"]
    assert len(catalog.responses[0][1]["experts"]) == 8

    invalid = Handler({})
    with pytest.raises(GatewayError) as error:
        handle(invalid, "POST", "/routing/run", {}, store, runner)
    assert error.value.code == 400

    with pytest.raises(GatewayError) as error:
        handle(Handler({}), "GET", "/routing/graph/missing", {}, store, runner)
    assert error.value.code == 404
