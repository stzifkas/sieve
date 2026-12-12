import re

from sieve.core import RawExecution, Severity, StructuredOutput, TextOutputItem
from sieve.parsers.common import ANSI, output, passthrough

COMMAND = re.compile(r"^(?:npm\s+(?:install|ci|i)|(?:yarn|pnpm)\s+(?:add|install))(?:\s|$)")
ERROR = re.compile(
    r"^(?:npm (?:ERR!|error)|gyp ERR!|error\b|ERR_PNPM_|.*\bYN00(?:01|35|41):)", re.I
)


class InstallParser:
    tool_type = "install"

    def supports(self, execution: RawExecution) -> bool:
        return bool(COMMAND.match(execution.command))

    def parse(self, execution: RawExecution) -> StructuredOutput:
        raw = ANSI.sub("", execution.combined_output)
        tool = execution.command.split()[0]
        if not execution.exit_code:
            counts = re.search(r"(?im)^(?:added |packages: \+|success saved )(\d+)", raw)
            if not counts and not re.search(
                r"(?im)^(?:up to date|already up to date|done\b|"
                r"removed \d+|changed \d+|.*YN0000: .*Done)",
                raw,
            ):
                return passthrough(execution, tool)
            summary = f"{tool}: installed {counts[1]} packages" if counts else f"{tool}: complete"
            warnings = re.findall(r"^.*(?:vulnerabilit(?:y|ies)|audit fix).*$", raw, re.M)
            if warnings:
                summary += "\n" + "\n".join(warnings)
            return output(execution, tool, "install", summary, [])
        lines = raw.splitlines()
        start = next((i for i, line in enumerate(lines) if ERROR.match(line.strip())), None)
        if start is None:
            return passthrough(execution, tool)
        block = "\n".join(
            line
            for line in lines[start:]
            if line.strip() and not re.match(r"^(npm (?:notice|warn)|Progress:|info Visit)", line)
        )
        return output(
            execution,
            tool,
            "install",
            block.splitlines()[0],
            [TextOutputItem(block, Severity.ERROR)],
        )
