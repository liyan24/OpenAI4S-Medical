"""The ``run_python`` native tool: a fenced Python cell in a tool-call envelope.

Tool-call-trained models look for a run-file/run-code tool and, finding none,
write a script with ``write_file`` and then re-read it instead of executing.
This tool gives that habit a real target. It is declared here so the registry,
catalog and provider schemas can describe it, but the dispatcher cannot run
code: the CLI and Web action executors intercept the call *before* dispatch
and route it through the ordinary Cell channel (admission, pre-exec safety
gate, persistent kernel, artifact capture, streaming), then pack the cell
observation into this call's canonical tool result. ``execute()`` is the
fallback for paths that still reach the dispatcher (the legacy fenced
```tool convention), and it fails soft.
"""

from __future__ import annotations

from typing import Any, Callable

from openai4s.tools.base import Tool

RUN_PYTHON_TOOL_NAME = "run_python"

#: Read one workspace file the way a model-issued ``read_text_file`` call does
#: (the dispatcher's permission, secret-path and audit envelope), returning its
#: text or a Host soft-fail dict.
ReadWorkspaceFile = Callable[[str], Any]


def resolve_run_python_code(
    arguments: dict, read_file: ReadWorkspaceFile
) -> tuple[str | None, str | None]:
    """Resolve the source one valid call asks for: ``(code, error)``.

    ``arguments`` has already passed ``RunPythonTool.validation_error``, so
    exactly one of ``code``/``path`` is present. A read failure, a binary file,
    or a truncated read window is a soft error — the model gets text it can
    recover from, never an exception.
    """
    code = arguments.get("code")
    if code is not None:
        return str(code), None
    path = str(arguments.get("path") or "")
    try:
        read = read_file(path)
    except Exception as error:  # noqa: BLE001 — the read envelope soft-fails
        return None, f"could not read {path!r}: {error}"
    if isinstance(read, dict) and set(read.keys()) == {"error"}:
        return None, str(read["error"])
    if not isinstance(read, dict) or read.get("binary"):
        return None, f"{path!r} is not a UTF-8 text file"
    if read.get("truncated"):
        # A partial script must never run: the missing tail is exactly where
        # the model would have put the call it cares about.
        return None, (
            f"{path!r} exceeds the read window; pass the source as `code` "
            "or point `path` at a smaller file"
        )
    return str(read.get("content") or ""), None


class RunPythonTool(Tool):
    """Declare ``run_python``; execution lives in the agent executors."""

    name = RUN_PYTHON_TOOL_NAME
    host_method = "run_python"
    description = (
        "Execute Python in this session's persistent kernel — the SAME kernel "
        "a fenced ```python code cell runs in, sharing its namespace, the "
        "injected host.* API (including host.submit_output), safety screening, "
        "timeouts and artifact capture. Provide exactly one of `code` (inline "
        "source) or `path` (a workspace .py file, read and executed). Long "
        "output is truncated to this tool's result limit. If your reply also "
        "contains a fenced code cell, only the tool calls run — the fenced "
        "cell is NOT executed."
    )
    parameters = {
        "properties": {
            "code": {
                "type": "string",
                "minLength": 1,
                "description": "Inline Python source to execute.",
            },
            "path": {
                "type": "string",
                "minLength": 1,
                "description": "Workspace .py file to read and execute.",
            },
        },
        # The JSON-schema subset cannot express one-of: the XOR is enforced by
        # validation_error below, which runs before any dispatch.
        "required": [],
    }
    read_only = False
    # A fenced cell needs no per-run approval, and this call IS a fenced cell
    # through the same channel; the pre-exec safety gate is the screen.
    requires_approval = False
    side_effect_class = "high_risk"
    # Files the executed code writes are captured as Artifacts by the cell
    # channel's receipt scope, not by the control-tool write capture, so the
    # tool itself does not declare writes_files.
    resource_key_prefix = "workspace"
    resource_target_key = "path"
    # format_observation budgets one cell's stdout/stderr at 12k chars per
    # section with a workspace spill; 30k keeps the budgeted observation whole.
    output_limit = 30_000

    def validation_error(self, arguments: Any) -> str | None:
        detail = super().validation_error(arguments)
        if detail is not None:
            return detail
        if not isinstance(arguments, dict):
            return "invalid arguments: expected a JSON object"
        has_code = bool(str(arguments.get("code") or "").strip())
        has_path = bool(str(arguments.get("path") or "").strip())
        if has_code == has_path:
            return "invalid arguments: provide exactly one of 'code' or 'path'"
        return None

    def execute(self, context: Any, arguments: dict) -> dict:
        # Reached only through the dispatcher (legacy ```tool blocks, in-kernel
        # host wire): the cell channel lives in the agent executors, which
        # intercept native run_python calls before dispatch. Soft-fail here
        # rather than opening a second execution path beside the kernel's.
        return {
            "error": "run_python is executed by the agent runtime as a "
            "provider-native tool call; on this channel, reply with a fenced "
            "```python cell instead"
        }


__all__ = ["RUN_PYTHON_TOOL_NAME", "RunPythonTool", "resolve_run_python_code"]
