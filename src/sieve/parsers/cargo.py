import re

from sieve.core import (
    DiagnosticItem,
    OutputItem,
    RawExecution,
    Severity,
    StructuredOutput,
    TestResult,
)
from sieve.parsers.common import ANSI, output, passthrough

DIAG = re.compile(r"^(error|warning)(?:\[(\w+)\])?: (.+)\n[ \t]*--> (.+?):(\d+):(\d+)", re.M)
PANIC = re.compile(r"^---- (.+) stdout ----$", re.M)
TOTAL = re.compile(r"^test result: (?:ok|FAILED)\. (\d+) passed; (\d+) failed", re.M)


class CargoParser:
    tool_type = "cargo"

    def supports(self, execution: RawExecution) -> bool:
        raw = execution.combined_output
        return bool(
            re.match(r"cargo (test|build|check)\b", execution.command)
            or DIAG.search(raw)
            or TOTAL.search(raw)
        )

    def parse(self, execution: RawExecution) -> StructuredOutput:
        raw = ANSI.sub("", execution.combined_output)
        items: list[OutputItem] = []
        diagnostics = list(DIAG.finditer(raw))
        for i, match in enumerate(diagnostics):
            severity, code, message, file, line, col = match.groups()
            stop = diagnostics[i + 1].start() if i + 1 < len(diagnostics) else len(raw)
            block = raw[match.end() : stop]
            label = re.search(r"\|[ \t]*\^+[ \t]+(.+)", block)
            help_line = re.search(r"^[ \t=]*help: (.+)", block, re.M)
            if label:
                message += ": " + label[1]
            items.append(
                DiagnosticItem(
                    Severity(severity),
                    file,
                    int(line),
                    int(col),
                    code,
                    message,
                    "cargo",
                    [help_line[1]] if help_line else [],
                )
            )
        panics = list(PANIC.finditer(raw))
        for i, match in enumerate(panics):
            block = raw[match.end() : panics[i + 1].start() if i + 1 < len(panics) else len(raw)]
            location = re.search(r"(\S+\.rs):(\d+)(?::\d+)?", block) or re.search(
                r"(\S+\.rs) .*line (\d+)", match[1]
            )
            assertion = re.search(r"left: (.+)\n\s*right: (.+)", block)
            message = next(
                (
                    s.strip()
                    for s in block.splitlines()
                    if s.strip() and not s.startswith("thread ")
                ),
                "panicked",
            )
            if assertion:
                message = f"left: {assertion[1]}, right: {assertion[2]}"
            target = re.findall(r"^\s*(?:Running|Doc-tests) (.+)", raw[: match.start()], re.M)
            prefix = target[-1].split(" (")[0] + "::" if target else ""
            items.append(
                TestResult(
                    prefix + match[1],
                    "failed",
                    location[1] if location else "",
                    int(location[2]) if location else None,
                    message=message,
                )
            )
        totals = TOTAL.findall(raw)
        failed = sum(int(n) for _, n in totals)
        passed = sum(int(n) for n, _ in totals)
        if failed != len(panics) or (
            execution.exit_code
            and not failed
            and not any(
                isinstance(t, DiagnosticItem) and t.severity == Severity.ERROR for t in items
            )
        ):
            return passthrough(execution, "cargo")
        if totals:
            complete = not re.search(
                r"^error(?:\[.*?\])?: (?!test failed)|[1-9]\d* (?:ignored|filtered out)", raw, re.M
            )
            return output(
                execution, "cargo", "tests", f"{failed} failed, {passed} passed", items, complete
            )
        if diagnostics or ("Finished " in raw and not execution.exit_code):
            return output(execution, "cargo", "diagnostics", f"{len(items)} diagnostics", items)
        return passthrough(execution, "cargo")
