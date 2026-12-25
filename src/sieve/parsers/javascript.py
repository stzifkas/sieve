import re

from sieve.core import OutputItem, RawExecution, StructuredOutput, TestResult
from sieve.parsers.common import ANSI, output, passthrough

HEADER = re.compile(r"^[ \t]*FAIL\s+(.+?\.[cm]?[jt]sx?)(?:\s+\([^)]+\))?(?: > (.+))?$", re.M)
TEST = re.compile(r"^[ \t]*\u25cf (.+)$", re.M)
FRAME = re.compile(r"([^\s()]+\.[cm]?[jt]sx?):(\d+)(?::\d+)?")
COUNTS = re.compile(r"^[ \t]*Tests\s*:?\s+(\d+ .+)$", re.M)


class JavascriptParser:
    tool_type = "javascript"

    def supports(self, execution: RawExecution) -> bool:
        raw = ANSI.sub("", execution.combined_output)
        return bool(
            re.search(r"^(?:(?:npx|pnpm exec|yarn) )?(?:jest|vitest)(?:\s|$)", execution.command)
            or (HEADER.search(raw) and COUNTS.search(raw))
            or re.search(r"^Test Suites: .* total", raw, re.M)
        )

    def parse(self, execution: RawExecution) -> StructuredOutput:
        raw = ANSI.sub("", execution.combined_output)
        tool = "vitest" if ("vitest" in execution.command or "Test Files" in raw) else "jest"
        counts = COUNTS.search(raw)
        summary = counts[1].strip() if counts else "suite error"
        items: list[OutputItem] = []
        headers = list(HEADER.finditer(raw))
        for index, header in enumerate(headers):
            file, chain = header.groups()
            end = headers[index + 1].start() if index + 1 < len(headers) else len(raw)
            suite = raw[header.end() : end]
            names = list(TEST.finditer(suite))
            if chain:
                self._failure(items, file, chain, suite)
            elif names:
                for i, name in enumerate(names):
                    stop = names[i + 1].start() if i + 1 < len(names) else len(suite)
                    self._failure(items, file, name[1], suite[name.end() : stop])
            else:
                self._failure(items, file, "suite", suite)
        failures = re.search(r"(\d+) failed", summary)
        if (failures and int(failures[1]) != len(items)) or (
            not items and (execution.exit_code or not counts or "passed" not in summary)
        ):
            return passthrough(execution, tool)
        complete = bool(
            counts
            and (not execution.exit_code or failures)
            and "skipped" not in summary
            and "todo" not in summary
            and not re.search(
                r"interrupted|suite failed to run|--bail", raw + execution.command, re.I
            )
        )
        return output(execution, tool, "tests", summary, items, complete)

    def _failure(self, items: list[OutputItem], file: str, chain: str, block: str) -> None:
        frame = next((m for m in FRAME.finditer(block) if "node_modules" not in m[1]), None)
        values = re.search(r"Expected:\s*(.+)\n\s*Received:\s*(.+)", block)
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        message = next(
            (line for line in lines if re.search(r"Error:|Snapshot name:", line)),
            lines[0] if lines else chain,
        )
        diff = [line for line in lines if line.startswith(("- ", "+ "))][:4]
        if diff:
            message += " " + " ".join(diff)
        items.append(
            TestResult(
                f"{file}::{chain}",
                "failed",
                frame[1] if frame else file,
                int(frame[2]) if frame else None,
                expected=values[1] if values else None,
                actual=values[2] if values else None,
                message=message,
            )
        )
