from __future__ import annotations

from sieve.config import CompressConfig
from sieve.core import RawExecution, StructuredOutput
from sieve.parsers import (
    CargoParser,
    EslintParser,
    GccParser,
    GenericParser,
    GoParser,
    InstallParser,
    JavascriptParser,
    MypyParser,
    PipParser,
    PytestParser,
    PythonTracebackParser,
    RuffParser,
    TscParser,
)
from sieve.parsers.base import OutputParser


class ParserRouter:
    def __init__(self, config: CompressConfig):
        # Order matters: more specific matchers first. Pytest before generic
        # Python traceback (a failing pytest run also contains a traceback).
        # Mypy before gcc — both share the file:line:col: error: shape, but
        # mypy lines have a trailing [code] tag we use to disambiguate.
        self.parsers: list[OutputParser] = [
            InstallParser(),
            JavascriptParser(),
            GoParser(),
            CargoParser(),
            RuffParser(),
            PytestParser(config),
            PipParser(config),
            EslintParser(config),
            TscParser(config),
            MypyParser(config),
            GccParser(config),
            PythonTracebackParser(config),
        ]
        self.fallback = GenericParser(config)
        self.by_tool = {parser.tool_type: parser for parser in self.parsers}

    def route(self, execution: RawExecution) -> OutputParser:
        words = execution.command.split()
        if words[:1] == ["npx"]:
            words = words[1:]
        if words[:2] in (["python", "-m"], ["python3", "-m"]):
            words = words[2:]
        if words:
            name = words[0]
            key = "javascript" if name in {"jest", "vitest"} else name
            direct = self.by_tool.get(key)
            if direct and key not in {"javascript", "install"} and direct.supports(execution):
                return direct
            if name in {"jest", "vitest"}:
                return self.by_tool[key]
        for parser in self.parsers:
            if parser.supports(execution):
                return parser
        return self.fallback

    def parse(self, execution: RawExecution) -> StructuredOutput:
        parser = self.route(execution)
        return parser.parse(execution)
