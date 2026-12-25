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

DIAG = re.compile(r"^(.+?\.go):(\d+)(?::(\d+))?: (.+)$", re.M)
FAIL = re.compile(r"^[ \t]*--- FAIL: (\S+)", re.M)
PANIC = re.compile(r"^panic: (.+)", re.M)
PACKAGE = re.compile(r"^FAIL[ \t]+(\S+)(?:[ \t]+.*)?$", re.M)


class GoParser:
    tool_type = "go"

    def supports(self, execution: RawExecution) -> bool:
        raw = execution.combined_output
        return bool(
            re.match(r"go (test|build|vet)\b", execution.command)
            or DIAG.search(raw)
            or (FAIL.search(raw) and PACKAGE.search(raw))
        )

    def parse(self, execution: RawExecution) -> StructuredOutput:
        raw = ANSI.sub("", execution.combined_output)
        items: list[OutputItem] = []
        for match in DIAG.finditer(raw):
            file, line, col, message = match.groups()
            if file.startswith((" ", "\t")):
                continue
            items.append(
                DiagnosticItem(
                    Severity.ERROR, file, int(line), int(col) if col else None, None, message, "go"
                )
            )
        diagnostics = len(items)
        failures = list(FAIL.finditer(raw))
        for i, match in enumerate(failures):
            block = raw[
                match.end() : failures[i + 1].start() if i + 1 < len(failures) else len(raw)
            ]
            package = PACKAGE.search(raw, match.end())
            name = (package[1] + "::" if package else "") + match[1]
            location = re.search(r"(\S+\.go):(\d+): (.+)", block)
            file, line, msg = location.groups() if location else ("", "", "failed")
            panic = PANIC.search(block)
            if panic:
                msg = "panic: " + panic[1]
                frame = next(
                    (
                        m
                        for m in re.finditer(r"(\S+\.go):(\d+)", block[panic.end() :])
                        if not re.search(r"/(?:runtime|testing)/", m[1])
                    ),
                    None,
                )
                if frame:
                    file, line = frame.groups()
            if (
                not location
                and not panic
                and not re.search(r"--- FAIL: " + re.escape(match[1]) + "/", raw)
            ):
                return passthrough(execution, "go")
            items.append(TestResult(name, "failed", file, int(line) if line else None, message=msg))
        passed = len(re.findall(r"^ok\s+\S+", raw, re.M))
        if PANIC.search(raw) and not failures:
            return passthrough(execution, "go")
        if not items and (execution.exit_code or not passed):
            return passthrough(execution, "go")
        if diagnostics and not failures and not passed:
            return output(execution, "go", "diagnostics", f"{diagnostics} diagnostics", items)
        complete = bool(
            (passed or PACKAGE.search(raw))
            and not diagnostics
            and not PANIC.search(raw)
            and not re.search(r"timeout|build failed|SKIP", raw)
        )
        return output(
            execution,
            "go",
            "tests",
            f"{len(failures)} failed, {passed} packages passed",
            items,
            complete,
        )
