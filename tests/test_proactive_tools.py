import pytest

from openai4s.config import Config
from openai4s.host_dispatch import HostDispatcher
from openai4s.proactive.execution_context import (
    ProactiveExecutionContext,
    bind_proactive_execution,
)
from openai4s.tools.catalog import SessionToolCatalog
from openai4s.tools.proactive import ProactiveStatusTool
from openai4s.tools.registry import FILE_TOOL_TYPES, TOOL_TYPES, get_tool
from openai4s.tools.taxonomy import READ_ONLY, RUNTIME_MUTATION

pytestmark = pytest.mark.unit


def test_registration_order_metadata_and_progressive_catalog():
    assert [tool.__name__ for tool in TOOL_TYPES[-3:]] == [
        "ProactiveStatusTool",
        "ProactiveAcceptTool",
        "ProactiveStopTool",
    ]
    assert [tool.__name__ for tool in FILE_TOOL_TYPES] == [
        tool.__name__ for tool in TOOL_TYPES[:6]
    ]
    status = get_tool("proactive_status")
    accept = get_tool("proactive_accept")
    stop = get_tool("proactive_stop")
    assert status.requires_approval is False
    assert status.read_only is True
    assert status.side_effect_class == READ_ONLY
    assert status.output_limit == 50_000
    assert status.resource_keys({}) == ("proactive:*",)
    for tool, target in ((accept, "decision_id"), (stop, "ticket_id")):
        assert tool.requires_approval is True
        assert tool.side_effect_class == RUNTIME_MUTATION
        assert tool.resource_key_prefix == "proactive"
        assert tool.resource_target_key == target
        assert tool.screen_untrusted_output is True
    assert accept.native_precheck({"expected_trigger_sha256": "x" * 64})
    assert accept.native_precheck({"expected_trigger_sha256": "a" * 64}) is None
    catalog = SessionToolCatalog()
    assert "proactive_status" not in {spec.name for spec in catalog.specs_for([])}
    specs = catalog.specs_for([{"role": "user", "content": "请查看科研工单和建议"}])
    assert {"proactive_status", "proactive_accept", "proactive_stop"} <= {
        spec.name for spec in specs
    }


def test_execute_only_invokes_runtime():
    calls = []

    class Runtime:
        def invoke(self, method, arguments):
            calls.append((method, arguments))
            return {"tickets": []}

    result = ProactiveStatusTool().execute(Runtime(), {"limit": 5})
    assert result == {"tickets": []}
    assert calls == [("proactive_status", {"limit": 5})]


def test_default_off_host_methods_fail_soft(tmp_path):
    dispatcher = HostDispatcher(Config(data_dir=tmp_path))
    result = dispatcher._m_proactive_status({"actor_id": "model-claimed-admin"})
    assert set(result) == {"error"}
    assert "disabled" in result["error"]


def test_mandate_denies_methods_and_clamps_his_rows_without_changing_unbound(tmp_path):
    dispatcher = HostDispatcher(Config(data_dir=tmp_path))
    seen = []
    dispatcher._m_his_query = lambda spec: seen.append(spec) or {"rows": []}
    assert dispatcher("his_query", [{"limit": 500}]) == {"rows": []}
    assert seen[-1]["limit"] == 500
    context = ProactiveExecutionContext(
        ticket_id="tkt-1",
        assignment_id="asg-1",
        mandate_id="mnd-1",
        mandate_sha256="a" * 64,
        policy_version_id="pol-1",
        worker_slot="auto",
        actor_id="doctor-1",
        require_plan=False,
        require_result_review=True,
        allowed_methods=frozenset({"his_query"}),
        max_rows=100,
    )
    with bind_proactive_execution(context):
        assert dispatcher("proactive_status", [{}]) == {
            "error": "mandate_denied: proactive_status is not allowed by this work order"
        }
        assert dispatcher("his_query", [{"limit": 500}]) == {"rows": []}
        assert seen[-1]["limit"] == 100
        assert dispatcher("his_query", [{}]) == {"rows": []}
        assert seen[-1]["limit"] == 100
