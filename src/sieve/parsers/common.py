from __future__ import annotations

import re

from sieve.core import OutputItem, RawExecution, StructuredOutput, status_from_exit_code

ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def output(
    execution: RawExecution,
    tool: str,
    kind: str,
    summary: str,
    items: list[OutputItem],
    complete: bool = False,
) -> StructuredOutput:
    raw = execution.combined_output
    return StructuredOutput(
        tool,
        status_from_exit_code(execution.exit_code),
        summary,
        items,
        len(raw.splitlines()),
        len(items) + 1,
        raw,
        {"kind": kind, "complete": complete},
    )


def passthrough(execution: RawExecution, tool: str) -> StructuredOutput:
    return output(execution, tool, "raw", execution.combined_output, [])
