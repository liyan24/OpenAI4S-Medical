"""run_python: a Python cell in a provider-native tool-call envelope.

The tool exists for tool-call-trained models that look for a run-code tool.
Every path below asserts the same contract: the call executes through the
ordinary Cell channel (admission, pre-exec safety gate, persistent kernel),
and the history gains one canonical tool result bound to the call's id, so
the next provider request is always wire-legal.
"""

from __future__ import annotations

import copy
import json
from types import SimpleNamespace

from openai4s.agent.actions import NativeToolBatch, NativeToolCall
from openai4s.agent.engine import AgentEngine
from openai4s.agent.models import ModelReply, RunState
from openai4s.agent.runtime import (
    CompletionSignal,
    LocalActionExecutor,
    format_run_python_result,
)
from openai4s.server.agent_run import WebActionExecutor, WebEventSink
from openai4s.tools import (
    SIDE_EFFECT_CLASSES,
    SessionToolCatalog,
    control_tool_specs,
    get_tool,
)


def _call(
    call_id: str = "call_0",
    *,
    name: str = "run_python",
    arguments: dict | None = None,
    parse_error: str | None = None,
) -> NativeToolCall:
    if arguments is None and parse_error is None:
        arguments = {"code": "print(6 * 7)"}
    return NativeToolCall(
        id=call_id,
        wire_id=call_id,
        name=name,
        ordinal=0,
        raw_arguments=(
            "{bad"
            if parse_error
            else json.dumps(arguments or {}, separators=(",", ":"))
        ),
        arguments=arguments,
        parse_error=parse_error,
        provider_meta={"provider": "test"},
    )


def _reply(content: str = "", *, tool_calls=()) -> dict:
    message = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = list(tool_calls)
    return {
        "content": content,
        "usage": {},
        "finish_reason": "stop",
        "tool_calls": list(tool_calls),
        "assistant_message": message,
    }


class FakeModel:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def complete(self, messages, on_delta):
        del on_delta
        self.calls.append(copy.deepcopy(list(messages)))
        if not self.replies:
            raise AssertionError("provider called more often than scripted")
        return self.replies.pop(0)


class FakeDispatcher:
    def __init__(self, last_output=None, read_result=None):
        self.last_output = last_output
        self.read_result = read_result or {
            "path": "cell1.py",
            "content": "print('from file')\n",
        }
        self.calls = []

    def __call__(self, method, args):
        self.calls.append((method, args))
        if method == "read_file":
            return dict(self.read_result)
        return {"ok": True}


class FakeKernel:
    def __init__(self, result=None, after_execute=None):
        self.result = result or {
            "stdout": "42\n",
            "stderr": "",
            "error": None,
            "usage": {},
        }
        self.after_execute = after_execute
        self.calls = []

    def execute(self, code, origin=None):
        self.calls.append((code, origin))
        if self.after_execute is not None:
            self.after_execute()
        return self.result


def _executor(*, kernel=None, dispatcher=None, gate=None, **overrides):
    return LocalActionExecutor(
        kernel or FakeKernel(),
        dispatcher or FakeDispatcher(),
        gate or (lambda code, messages: None),
        lambda code: {"stdout": "R", "error": None},
        **overrides,
    )


# --- tool declaration -------------------------------------------------------


def test_run_python_registration_contract():
    tool = get_tool("run_python")
    assert tool is not None
    assert tool.host_method == "run_python"
    assert tool.read_only is False
    assert tool.requires_approval is False
    assert tool.side_effect_class in SIDE_EFFECT_CLASSES
    assert tool.side_effect_class != "read_only"
    assert any(spec.name == "run_python" for spec in control_tool_specs())


def test_run_python_is_always_in_the_session_catalog_projection():
    catalog = SessionToolCatalog()
    # "core" is an always-on group: the tool must be visible without any
    # keyword activation, like the file tools it replaces a loop over.
    assert any(
        spec.name == "run_python" for spec in catalog.specs_for([{"role": "user"}])
    )


def test_run_python_requires_exactly_one_source():
    tool = get_tool("run_python")
    assert tool.validation_error({}) is not None
    assert tool.validation_error({"code": "print(1)", "path": "cell1.py"}) is not None
    assert tool.validation_error({"code": "", "path": ""}) is not None
    assert tool.validation_error({"code": "print(1)"}) is None
    assert tool.validation_error({"path": "cell1.py"}) is None


def test_run_python_dispatcher_fallback_fails_soft():
    # The legacy ```tool channel reaches execute() through the dispatcher; it
    # must refuse softly rather than open a second execution path.
    result = get_tool("run_python").execute(None, {"code": "print(1)"})
    assert set(result.keys()) == {"error"}


# --- CLI executor -----------------------------------------------------------


def test_run_python_executes_on_the_persistent_kernel_and_answers_the_call():
    kernel = FakeKernel()
    outcome = _executor(kernel=kernel).execute(
        NativeToolBatch((_call(),)), ModelReply(), RunState([{"role": "user"}])
    )

    assert kernel.calls == [("print(6 * 7)", "agent")]
    assert list(outcome.history_messages) == [
        {
            "role": "tool",
            "tool_call_id": "call_0",
            "wire_id": "call_0",
            "name": "run_python",
            "content": "[Tool: run_python]\n[Observation]\nstdout:\n42",
            "is_error": False,
        }
    ]
    assert outcome.completion is None and outcome.stop_reason is None


def test_run_python_path_reads_the_workspace_file_through_the_dispatcher():
    kernel = FakeKernel()
    dispatcher = FakeDispatcher()
    outcome = _executor(kernel=kernel, dispatcher=dispatcher).execute(
        NativeToolBatch(
            (
                _call(
                    arguments={"path": "cell1.py"},
                ),
            )
        ),
        ModelReply(),
        RunState([]),
    )

    assert ("read_file", [{"path": "cell1.py"}]) in dispatcher.calls
    assert kernel.calls == [("print('from file')\n", "agent")]
    assert outcome.history_messages[0]["is_error"] is False


def test_run_python_path_read_failure_soft_fails_without_touching_the_kernel():
    kernel = FakeKernel()
    dispatcher = FakeDispatcher(read_result={"error": "read_file: no such file"})
    outcome = _executor(kernel=kernel, dispatcher=dispatcher).execute(
        NativeToolBatch(
            (
                _call(
                    arguments={"path": "missing.py"},
                ),
            )
        ),
        ModelReply(),
        RunState([]),
    )

    assert kernel.calls == []
    message = outcome.history_messages[0]
    assert message["is_error"] is True
    assert "no such file" in message["content"]


def test_run_python_without_a_source_or_with_both_never_runs():
    kernel = FakeKernel()
    for arguments in ({}, {"code": "print(1)", "path": "cell1.py"}):
        outcome = _executor(kernel=kernel).execute(
            NativeToolBatch((_call(arguments=arguments),)), ModelReply(), RunState([])
        )
        message = outcome.history_messages[0]
        assert message["is_error"] is True
        assert "exactly one" in message["content"]
    assert kernel.calls == []


def test_run_python_gate_refusal_is_a_tool_error_not_a_crash():
    kernel = FakeKernel()
    outcome = _executor(
        kernel=kernel, gate=lambda code, messages: "blocked by static safety review"
    ).execute(NativeToolBatch((_call(),)), ModelReply(), RunState([]))

    assert kernel.calls == []
    message = outcome.history_messages[0]
    assert message["is_error"] is True
    assert "blocked by static safety review" in message["content"]


def test_run_python_python_error_is_a_normal_cell_result():
    kernel = FakeKernel(
        {"stdout": "", "stderr": "", "error": "ValueError: boom", "usage": {}}
    )
    outcome = _executor(kernel=kernel).execute(
        NativeToolBatch((_call(),)), ModelReply(), RunState([])
    )

    message = outcome.history_messages[0]
    assert message["is_error"] is False
    assert "ERROR" in message["content"]
    assert "ValueError: boom" in message["content"]


def test_run_python_kernel_exception_becomes_a_tool_error():
    class ExplodingKernel(FakeKernel):
        def execute(self, code, origin=None):
            raise RuntimeError("worker died")

    outcome = _executor(kernel=ExplodingKernel()).execute(
        NativeToolBatch((_call(),)), ModelReply(), RunState([])
    )

    message = outcome.history_messages[0]
    assert message["is_error"] is True
    assert "worker died" in message["content"]


def test_run_python_submit_output_completes_the_run():
    submitted = {"output": {"answer": 42}, "completion_bullets": ["Computed it"]}
    dispatcher = FakeDispatcher()
    kernel = FakeKernel(
        after_execute=lambda: setattr(dispatcher, "last_output", submitted)
    )
    state = RunState([{"role": "user", "content": "compute"}])

    outcome = _executor(kernel=kernel, dispatcher=dispatcher).execute(
        NativeToolBatch((_call(arguments={"code": "host.submit_output(...)"}),)),
        ModelReply(),
        state,
    )

    assert outcome.completion is submitted
    assert outcome.stop_reason is None
    evidence = state.metadata["execution_evidence"]
    assert evidence["cells"] == 1


def test_run_python_completion_ends_an_engine_run_as_submitted():
    submitted = {"output": {"answer": 42}, "completion_bullets": ["Computed it"]}
    dispatcher = FakeDispatcher()
    kernel = FakeKernel(
        after_execute=lambda: setattr(dispatcher, "last_output", submitted)
    )
    executor = _executor(kernel=kernel, dispatcher=dispatcher)
    model = FakeModel([_reply(tool_calls=[_call()])])
    engine = AgentEngine(
        model,
        executor,
        completion=CompletionSignal(lambda: dispatcher.last_output),
        max_turns=5,
    )

    result = engine.run([{"role": "user", "content": "compute"}])

    assert result.stop_reason == "submitted"
    assert result.completion is submitted
    assert len(model.calls) == 1


def test_run_python_tool_result_feeds_the_next_provider_request():
    executor = _executor()
    model = FakeModel(
        [
            _reply(tool_calls=[_call("call_0")]),
            _reply(tool_calls=[_call("call_1", arguments={"code": "print(2)"})]),
        ]
    )
    engine = AgentEngine(model, executor, max_turns=2)

    result = engine.run([{"role": "user", "content": "two steps"}])

    assert result.stop_reason == "max_turns"
    second_request = model.calls[1]
    assistant_index = next(
        index
        for index, message in enumerate(second_request)
        if message.get("role") == "assistant" and message.get("tool_calls")
    )
    followup = second_request[assistant_index + 1]
    assert followup["role"] == "tool"
    assert followup["tool_call_id"] == "call_0"
    assert followup["is_error"] is False
    assert "stdout:\n42" in followup["content"]


def test_run_python_displaces_a_fenced_cell_with_the_existing_note():
    executor = _executor()
    reply = _reply(
        "```python\nprint('never runs')\n```\n",
        tool_calls=[_call()],
    )
    model = FakeModel([reply])
    engine = AgentEngine(model, executor, max_turns=1)

    result = engine.run([{"role": "user", "content": "compute"}])

    tool_message = next(m for m in result.messages if m.get("role") == "tool")
    assert "stdout:\n42" in tool_message["content"]
    assert "was NOT executed" in tool_message["content"]


def test_run_python_boundary_refusal_stops_the_run_but_keeps_wire_history():
    from openai4s.egress import EgressBoundaryUnavailable

    def refuse(_action):
        raise EgressBoundaryUnavailable(
            {
                "code": "egress_boundary_unavailable",
                "reason": "sandbox not proven",
                "egress_mode": "allowlist",
                "sandbox": {},
                "remedy": [],
            }
        )

    kernel = FakeKernel()
    outcome = _executor(kernel=kernel, admit_cell=refuse).execute(
        NativeToolBatch((_call(),)), ModelReply(), RunState([])
    )

    assert kernel.calls == []
    assert outcome.stop_reason == "egress_boundary_unavailable"
    assert list(outcome.history_messages) == [
        {
            "role": "tool",
            "tool_call_id": "call_0",
            "wire_id": "call_0",
            "name": "run_python",
            "content": outcome.history_messages[0]["content"],
            "is_error": True,
        }
    ]
    assert "egress_boundary_unavailable" in outcome.history_messages[0]["content"]


def test_mixed_batch_runs_run_python_and_other_tools_in_order(monkeypatch):
    import openai4s.agent.runtime as runtime

    dispatched = []

    def fake_execute_tool_call(dispatcher, call):
        dispatched.append(call["name"])
        return f"[Tool: {call['name']}]\nok", True

    monkeypatch.setattr(runtime, "execute_tool_call", fake_execute_tool_call)
    kernel = FakeKernel()
    calls = (
        _call("call_0", name="list_dir", arguments={"path": "."}),
        _call("call_1", arguments={"code": "print('second')"}),
    )

    outcome = _executor(kernel=kernel).execute(
        NativeToolBatch(calls), ModelReply(), RunState([])
    )

    assert dispatched == ["list_dir"]
    assert kernel.calls == [("print('second')", "agent")]
    assert [m["tool_call_id"] for m in outcome.history_messages] == [
        "call_0",
        "call_1",
    ]
    assert all(m["is_error"] is False for m in outcome.history_messages)


def test_run_python_result_is_bounded_to_the_tool_limit():
    tool = get_tool("run_python")
    observation = format_run_python_result(
        FakeDispatcher(),
        {"stdout": "x" * 100_000, "stderr": "", "error": None},
        limit=int(tool.output_limit),
    )
    assert len(observation) <= int(tool.output_limit)
    assert "[truncated]" in observation or "omitted" in observation


# --- Web executor -----------------------------------------------------------


def _web_executor(dispatcher, *, execute_cell=None, **overrides) -> WebActionExecutor:
    events = WebEventSink(lambda _event: None, "frame-1", [], lambda _usage: None)
    return WebActionExecutor(
        dispatcher=lambda: dispatcher,
        apply_pending=overrides.pop("apply_pending", lambda: None),
        execute_cell=execute_cell
        or (lambda action: {"stdout": "42\n", "stderr": "", "error": None}),
        events=events,
        prose_nudge="submit-nudge",
        explore_nudge="explore-nudge",
        **overrides,
    )


def test_web_run_python_executes_through_the_session_cell_channel():
    executed = []

    def execute_cell(action):
        executed.append((action.language, action.code))
        return {"stdout": "42\n", "stderr": "", "error": None, "usage": {}}

    call = _call()
    outcome = _web_executor(
        SimpleNamespace(last_output=None), execute_cell=execute_cell
    ).execute(NativeToolBatch((call,)), ModelReply(tool_calls=(call,)), RunState([]))

    assert executed == [("python", "print(6 * 7)")]
    assert list(outcome.history_messages) == [
        {
            "role": "tool",
            "tool_call_id": "call_0",
            "wire_id": "call_0",
            "name": "run_python",
            "content": "[Tool: run_python]\n[Observation]\nstdout:\n42",
            "is_error": False,
        }
    ]


def test_web_run_python_submit_output_completes_the_run():
    dispatcher = SimpleNamespace(last_output=None)
    submitted = {"output": {"answer": 42}, "completion_bullets": ["Computed it"]}

    def execute_cell(_action):
        dispatcher.last_output = submitted
        return {"stdout": "", "stderr": "", "error": None, "usage": {}}

    call = _call(arguments={"code": "host.submit_output(...)"})
    outcome = _web_executor(dispatcher, execute_cell=execute_cell).execute(
        NativeToolBatch((call,)), ModelReply(tool_calls=(call,)), RunState([])
    )

    assert outcome.completion is submitted
    assert outcome.stop_reason is None


def test_web_run_python_validation_error_never_executes():
    def unexpected(action):
        raise AssertionError(f"invalid run_python call executed: {action!r}")

    call = _call(arguments={})
    outcome = _web_executor(
        SimpleNamespace(last_output=None), execute_cell=unexpected
    ).execute(NativeToolBatch((call,)), ModelReply(tool_calls=(call,)), RunState([]))

    message = outcome.history_messages[0]
    assert message["is_error"] is True
    assert "exactly one" in message["content"]


def test_web_run_python_path_reads_through_the_dispatcher():
    reads = []

    class Dispatcher:
        last_output = None

        def __call__(self, method, args):
            reads.append((method, args))
            return {"path": "cell1.py", "content": "print('from file')\n"}

    executed = []

    def execute_cell(action):
        executed.append(action.code)
        return {"stdout": "from file\n", "stderr": "", "error": None}

    call = _call(arguments={"path": "cell1.py"})
    outcome = _web_executor(Dispatcher(), execute_cell=execute_cell).execute(
        NativeToolBatch((call,)), ModelReply(tool_calls=(call,)), RunState([])
    )

    assert reads == [("read_file", [{"path": "cell1.py"}])]
    assert executed == ["print('from file')\n"]
    assert outcome.history_messages[0]["is_error"] is False


def test_web_run_python_admission_failure_is_a_tool_error():
    def refuse(_action):
        raise RuntimeError("environment not ready")

    call = _call()
    outcome = _web_executor(
        SimpleNamespace(last_output=None), admit_cell=refuse
    ).execute(NativeToolBatch((call,)), ModelReply(tool_calls=(call,)), RunState([]))

    message = outcome.history_messages[0]
    assert message["is_error"] is True
    assert "environment not ready" in message["content"]


def test_web_run_python_refused_cell_reports_the_refusal():
    def denied_cell(_action):
        return {"executed": False, "error": "auto budget exceeded", "result": ""}

    call = _call()
    outcome = _web_executor(
        SimpleNamespace(last_output=None), execute_cell=denied_cell
    ).execute(NativeToolBatch((call,)), ModelReply(tool_calls=(call,)), RunState([]))

    message = outcome.history_messages[0]
    assert message["is_error"] is True
    assert "auto budget exceeded" in message["content"]


def test_cli_run_python_executes_on_a_real_persistent_kernel(monkeypatch, tmp_path):
    """End to end on a real worker: two run_python calls share the kernel
    namespace a fenced cell would use, and host.submit_output ends the run."""
    import openai4s.agent.loop as loop_mod
    from openai4s.agent import Agent
    from openai4s.config import get_config

    replies = [
        {
            "content": "",
            "usage": {},
            "tool_calls": [
                {
                    "id": "call_0",
                    "wire_id": "call_0",
                    "name": "run_python",
                    "ordinal": 0,
                    "raw_arguments": "{}",
                    "arguments": {
                        "code": "shared_marker = 6 * 7\nprint(shared_marker)"
                    },
                }
            ],
        },
        {
            "content": "",
            "usage": {},
            "tool_calls": [
                {
                    "id": "call_1",
                    "wire_id": "call_1",
                    "name": "run_python",
                    "ordinal": 0,
                    "raw_arguments": "{}",
                    "arguments": {
                        "code": (
                            "host.submit_output("
                            "{'summary': f'value {shared_marker}'}, ['Computed it'])"
                        )
                    },
                }
            ],
        },
    ]

    def chat(messages, cfg, **kwargs):
        del messages, cfg, kwargs
        return replies.pop(0)

    monkeypatch.setattr(loop_mod, "chat", chat)
    monkeypatch.chdir(tmp_path)
    agent = Agent(cfg=get_config(), use_skills=False, allow_delegate=False)
    result = agent.run("Compute 6 * 7 and submit it")

    assert result["stop_reason"] == "submitted"
    # The second call read `shared_marker` from the first call's kernel state.
    assert result["submitted_output"]["output"]["summary"] == "value 42"
    transcript_text = "\n".join(
        turn["content"]
        for turn in result["transcript"]
        if turn["role"] == "observation"
    )
    assert "42" in transcript_text
