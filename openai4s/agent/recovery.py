"""Model context for explicitly continuing a stopped turn; never replay work."""

from __future__ import annotations

import re
from typing import Iterable

# File tool names whose same-action trips are usually the read-back/verify
# habit: the model writes a script, then re-reads or rewrites it instead of
# executing. Names only — arguments stay out of the note by design.
_FILE_VERIFY_TOOL_NAMES = frozenset({"read_text_file", "write_file", "edit_file"})

#: Shared wording for the file-loop correction, used by both the post-trip
#: recovery note and the mid-turn nudge (file_loop_nudge below).
FILE_LOOP_HINT = (
    " A file you wrote needs no re-read to confirm its contents. To execute "
    "Python, call the run_python tool (with `code` inline or a workspace .py "
    "file as `path`) or emit a fenced ```python code cell directly in your "
    "reply — both run on the same persistent kernel."
)


def recovery_message(
    reason: str,
    *,
    progress_reason: str | None = None,
    tool_names: Iterable[str] = (),
) -> dict[str, str] | None:
    """The same bounded note for live history and Action Ledger reconstruction.

    Only local reason codes and identifier-shaped tool names enter the note.
    Arguments, provider errors, and incomplete streamed actions are excluded.
    The next external user message starts a fresh circuit epoch, but must not
    erase the explanation of why the previous attempt stopped.
    """
    if reason == "no_progress":
        cause = {
            "same_action": "identical tool calls returned unchanged results",
            "similar_tool_error": "tool calls repeatedly produced the same error",
            "consecutive_malformed": "consecutive tool calls had invalid arguments",
            "long_text_repeat": "the same analysis was repeated without an action",
        }.get(progress_reason or "", "repeated actions made no progress")
        names = list(
            dict.fromkeys(
                name
                for name in tool_names
                if isinstance(name, str)
                and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}", name)
            )
        )[:8]
        target = " Recent tool identifiers: " + ", ".join(names) + "." if names else ""
        detail = (
            f"The previous turn stopped because {cause}.{target} "
            "Do not repeat the same tool calls with identical arguments or the same analysis. "
            "On continuation, use the recorded results to choose a different approach. "
            "If the task is blocked, explain the missing prerequisite and ask for the "
            "specific user input needed instead of starting the loop again."
        )
        if progress_reason == "same_action" and any(
            name in _FILE_VERIFY_TOOL_NAMES for name in names
        ):
            # Observed failure mode: the model announces "now I run the
            # analysis" but re-reads/rewrites the script file it just wrote,
            # because it looks for a run-file tool that does not exist.
            detail += (
                " If the repeated calls were reading back or rewriting a script "
                "file, that read-back is the loop:" + FILE_LOOP_HINT
            )
    elif reason in {"llm_stream_timeout", "llm_stream_interrupted"}:
        detail = (
            "The previous model response was interrupted before it completed. "
            "Its partial tool arguments and code were not executed. "
            "Earlier completed tool calls and cells remain recorded in this history. "
            "On continuation, inspect those results and continue only the unfinished work. "
            "Do not replay completed actions, resubmit jobs, or recreate existing artifacts "
            "merely because the model stream was interrupted."
        )
    elif reason in {"llm_deadline_exceeded", "llm_response_too_large"}:
        # A local limit cuts a committed reply off exactly the way an upstream
        # interruption does, so the same "do not replay" rule applies. Its own
        # branch, not a wider set on the one above: the cause is local, so the
        # remedy is a narrower next step rather than simply asking again, and
        # the wording has to stay true when the limit was reached before any
        # bytes were sent.
        limit = (
            "this call's total time limit"
            if reason == "llm_deadline_exceeded"
            else "this daemon's response size limit"
        )
        detail = (
            f"The previous turn stopped because it reached {limit}. "
            "Any partial tool arguments or code from that reply were not executed. "
            "Earlier completed tool calls and cells remain recorded in this history. "
            "On continuation, inspect those results and continue only the unfinished "
            "work, in a narrower step that fits within the limit. "
            "Do not replay completed actions, resubmit jobs, or recreate existing "
            "artifacts merely because the previous reply was cut off."
        )
    else:
        return None
    return {"role": "system", "content": "[Stopped turn recovery]\n" + detail}


#: The nudge fires one repeat before the circuit trips (streak 2 of 3): the
#: model still has a turn to change course without a stop and a user click.
FILE_LOOP_NUDGE_STREAK = 2


def file_loop_nudge(
    same_action_streak: int, call_names: Iterable[str]
) -> dict[str, str] | None:
    """Mid-turn correction for the file read-back loop, one stop before the trip.

    Returns a guidance message for the next model call when the same-action
    streak has reached :data:`FILE_LOOP_NUDGE_STREAK` on a batch made entirely
    of file verify tools; otherwise None. Duck-typed inputs keep this free of
    a progress_circuit import (which would be circular).
    """
    if same_action_streak < FILE_LOOP_NUDGE_STREAK:
        return None
    names = [name for name in call_names if isinstance(name, str)]
    if not names or not all(name in _FILE_VERIFY_TOOL_NAMES for name in names):
        return None
    return {
        "role": "system",
        "content": (
            "[Guidance] You repeated the same file call and the result did not "
            "change." + FILE_LOOP_HINT
        ),
    }
