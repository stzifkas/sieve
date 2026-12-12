import re

from sieve.core import DiagnosticItem, OutputItem, RawExecution, Severity, StructuredOutput
from sieve.parsers.common import ANSI, output, passthrough

CONCISE = re.compile(r"^(.+?):(\d+):(\d+): ([A-Z]+\d+) (.+)$", re.M)
FULL = re.compile(r"^([A-Z]+\d+) (.+)\n[ \t]*--> (.+?):(\d+):(\d+)", re.M)


class RuffParser:
    tool_type = "ruff"

    def supports(self, execution: RawExecution) -> bool:
        raw = ANSI.sub("", execution.combined_output)
        return bool(
            re.search(r"\bruff check\b", execution.command)
            or CONCISE.search(raw)
            or FULL.search(raw)
        )

    def parse(self, execution: RawExecution) -> StructuredOutput:
        raw = ANSI.sub("", execution.combined_output)
        items: list[OutputItem] = []
        for match in CONCISE.finditer(raw):
            file, line, col, code, message = match.groups()
            items.append(
                DiagnosticItem(Severity.ERROR, file, int(line), int(col), code, message, "ruff")
            )
        for match in FULL.finditer(raw):
            code, message, file, line, col = match.groups()
            items.append(
                DiagnosticItem(Severity.ERROR, file, int(line), int(col), code, message, "ruff")
            )
        if execution.exit_code > 1:
            return passthrough(execution, "ruff")
        totals = re.search(r"Found (\d+) errors?\.", raw)
        if totals and int(totals[1]) != len(items):
            return passthrough(execution, "ruff")
        if not items and (execution.exit_code or "All checks passed!" not in raw):
            return passthrough(execution, "ruff")
        summary = f"{len(items)} violations" if items else "All checks passed!"
        fixes = re.search(r"\d+ fixable", raw)
        if fixes:
            summary += ", " + fixes[0]
        return output(execution, "ruff", "diagnostics", summary, items)
