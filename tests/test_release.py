from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import chdir, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from benchmarks.corpus import FIXTURES, load_samples
from benchmarks.run import run_delta_scenario, run_single
from benchmarks.swe_bench_compare import summarize
from scripts.setup_codex_swe_bench_experiment import load_run_meta
from sieve import CompressConfig, CompressSession, OutputFormat, storage
from sieve.cli import main
from sieve.cli.rewrite import rewrite_shell_command
from sieve.core import DiagnosticItem, Severity
from sieve.hooks import claude_bash, cursor_shell

ROOT = FIXTURES.parents[1]


class ParserTests(unittest.TestCase):
    def test_corpus(self):
        samples = load_samples()
        self.assertGreaterEqual(len(samples), 60)
        for sample in samples:
            with self.subTest(category=sample.category, fixture=sample.name):
                result = CompressSession(CompressConfig(passthrough_on_error=False)).compress(
                    command=sample.command,
                    stdout=sample.stdout,
                    stderr=sample.stderr,
                    exit_code=sample.exit_code,
                )
                self.assertLessEqual(len(result.text), len(result.execution.combined_output))
                if sample.signals:
                    self.assertEqual(result.parsed.tool_type, sample.category)
                    for signal in sample.signals:
                        self.assertIn(signal, result.text)

    def test_original_corpus(self):
        results = [run_single(s) for s in load_samples(legacy=True)]
        self.assertEqual(len(results), 22)
        self.assertLessEqual(sum(r.compressed_chars for r in results), 5896 + 307)
        self.assertGreaterEqual(run_delta_scenario()["ratio"], 0.853)

    def test_separate_suites_and_incomplete_runs(self):
        session = CompressSession()
        data = (FIXTURES / "pytest/two_failures.txt").read_text()
        for cmd in ("pytest a", "pytest b"):
            self.assertNotIn("DELTA", session.compress(command=cmd, stdout=data, exit_code=1).text)
        session.compress(command="pytest a", stdout="Interrupted: 1 passed", exit_code=2)
        again = session.compress(command="pytest a", stdout=data, exit_code=1)
        self.assertIn("DELTA: unchanged", again.text)

    def test_new_framework_deltas(self):
        samples = load_samples()
        for tool, name in (
            ("jest", "single"),
            ("vitest", "single"),
            ("go", "failure"),
            ("cargo", "failure"),
        ):
            with self.subTest(tool=tool):
                sample = next(s for s in samples if s.category == tool and s.name == name + ".json")
                session = CompressSession()
                for repeat in (False, True):
                    result = session.compress(
                        command=sample.command, stdout=sample.stdout, exit_code=sample.exit_code
                    )
                    self.assertEqual("DELTA" in result.text, repeat)
                    self.assertTrue(result.parsed.test_results)
                if tool == "cargo":
                    err = next(s for s in samples if s.category == tool and s.name == "build.json")
                    session.compress(command=sample.command, stdout=err.stdout, exit_code=101)
                    self.assertIn(
                        "unchanged",
                        session.compress(
                            command=sample.command, stdout=sample.stdout, exit_code=101
                        ).text,
                    )

    def test_diagnostics_scoped(self):
        session = CompressSession()
        for tool, line, seen in (
            ("go", 2, False),
            ("ruff", 2, False),
            ("go", 3, False),
            ("go", 2, True),
        ):
            item = DiagnosticItem(Severity.ERROR, "file", line, 1, "F1", "error", tool)
            self.assertEqual(session.state.is_error_seen(item.signature)[0], seen)

    def test_final_stats_and_snapshot(self):
        session = CompressSession()
        out = session.compress(
            command="echo hi", stdout="hi", output_format=OutputFormat.STRUCTURED
        )
        session.compress(command="echo", stdout="")
        self.assertEqual(out.stats.total_compressed_chars, len(out.text))
        self.assertEqual(out.stats.tokens["chars/4"]["agent"], len(out.text) // 4)
        self.assertEqual(out.stats.commands["generic"]["runs"], 1)

    def test_explicit_tool_wins_over_output(self):
        raw = "test session starts\napp.py:1:1: F401 Unused\nFound 1 error."
        result = CompressSession().compress(command="ruff check", stdout=raw, exit_code=1)
        self.assertEqual(result.parsed.tool_type, "ruff")
        result = CompressSession().compress(command="ruff format pytest_.py", stdout="done")
        self.assertEqual(result.parsed.tool_type, "generic")

    def test_token_groups(self):
        session = CompressSession()
        session.compress(command="echo", stdout="abcdefgh")
        session.config.token_encoding = "cl100k_base"
        with patch("sieve.stats._encoder") as encoder:
            encoder.return_value.encode_ordinary.return_value = [1, 2, 3]
            result = session.compress(command="echo", stdout="<|endoftext|>")
        self.assertEqual(result.stats.tokens["chars/4"]["raw"], 2)
        self.assertEqual(result.stats.tokens["cl100k_base"]["raw"], 3)
        self.assertIsNone(result.stats.total_raw_tokens)

    def test_plain_empty(self):
        for command in ("go build", "pytest", "ruff check", "cargo build", "echo"):
            self.assertEqual(CompressSession().compress(command=command).text, "")


class HookTests(unittest.TestCase):
    def test_explicit_commands(self):
        for command in (
            "jest",
            "npx vitest run",
            "npm ci",
            "pnpm add lodash",
            "yarn install",
            "cargo check",
            "go build",
            "go vet",
            "go test ./...",
            "ruff check .",
            "pytest -k '#sieve:raw'",
            "pytest -k '--raw'",
        ):
            self.assertIn("sieve-run", rewrite_shell_command(command))
        for command in (
            "jest --watchAll",
            "vitest",
            "npm test",
            "cargo test --message-format=json",
            "go test -json",
            "pytest --junitxml=out.xml",
            "npm ci --json",
            "ruff check --output-format json",
            "npx jest --reporters junit",
            "ENV=x pytest # sieve:raw",
            "cargo test | head",
        ):
            self.assertEqual(rewrite_shell_command(command), command)

    def test_hook_sessions(self):
        for hook, tool, field in (
            (claude_bash, "Bash", "session_id"),
            (cursor_shell, "Shell", "conversation_id"),
        ):
            keys = []
            for cmd in ("pytest", "sieve raw last", "sieve stats", "sieve session reset"):
                data = {
                    "tool_name": tool,
                    field: "../demo ; unsafe",
                    "tool_input": {"command": cmd},
                }
                stream = io.StringIO()
                with patch("sys.stdin", io.StringIO(json.dumps(data))), redirect_stdout(stream):
                    hook.main()
                value = json.loads(stream.getvalue())
                new = (
                    value["updated_input"]
                    if tool == "Shell"
                    else value["hookSpecificOutput"]["updatedInput"]
                )["command"]
                self.assertNotIn("unsafe", new)
                keys.append(new.split("--session-id ")[1].split()[0])
            self.assertEqual(len(set(keys)), 1)


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(chdir(self.temp))
        self.enterContext(
            patch.dict(
                os.environ,
                {k: v for k, v in os.environ.items() if not k.startswith("SIEVE_")},
                clear=True,
            )
        )

    def invoke(self, *args, expected=0):
        stream, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(stream), redirect_stderr(errors):
            code = main(list(args))
        self.assertEqual(code, expected, errors.getvalue())
        return stream.getvalue()

    def test_scoped_cli(self):
        code = "import pathlib,sys; print(pathlib.Path(sys.argv[1]).read_text()); sys.exit(1)"

        def run(identifier):
            return self.invoke(
                "run",
                "--session-id",
                identifier,
                "--",
                sys.executable,
                "-c",
                code,
                str(FIXTURES / "pytest/two_failures.txt"),
                expected=1,
            )

        self.assertNotIn("DELTA", run("a"))
        self.assertIn("DELTA", run("a"))
        self.assertNotIn("DELTA", run("b"))
        self.assertFalse(list(Path(".").rglob("*.txt")))
        self.invoke("raw", "last", "--session-id", "a", expected=1)
        self.assertEqual(
            json.loads(self.invoke("stats", "--all-sessions", "--json"))["turns_processed"], 3
        )
        self.invoke("session", "reset", "--session-id", "a")
        self.assertNotIn("DELTA", run("a"))

    def test_capture_and_expiry(self):
        code = "import sys; print('progress\\n'*90); print('end',file=sys.stderr)"
        output = self.invoke("run", "--save-raw", "--", sys.executable, "-c", code)
        self.assertIn("sieve raw", output)
        self.assertEqual(self.invoke("raw", "last", "--stderr"), "end\n")
        key = self.invoke("raw", "list").split()[0]
        self.assertIn("end", self.invoke("raw", key))
        self.invoke("raw", "../outside", expected=1)
        stats = json.loads(self.invoke("stats", "--json"))
        self.assertEqual(stats["total_compressed_chars"], len(output.rstrip("\n")))
        path = storage.session_path()
        if os.name != "nt":
            self.assertEqual(path.stat().st_mode & 0o077, 0)
        os.utime(path, (1, 1))
        self.assertIn("0 turns", self.invoke("session", "show"))
        self.invoke("raw", "last", expected=1)

    def test_cache_limit_and_exports(self):
        result = subprocess.CompletedProcess(["demo"], 0, "hello", "")
        with patch("sieve.cli.run.subprocess.run", return_value=result):
            for _ in range(22):
                self.invoke("run", "--save-raw", "--", "demo")
                self.invoke("run", "--save-raw", "--save-raw-dir", "exports", "--", "demo")
        self.assertEqual(len(self.invoke("raw", "list").splitlines()), 20)
        self.assertEqual(len(list(Path("exports").glob("*.meta.json"))), 22)
        self.assertEqual(len(list(Path(".sieve").rglob("*.txt"))), 60)

    def test_raw_streams_and_token_metadata(self):
        result = subprocess.CompletedProcess(["go", "build"], 1, "hello  \n", "  world\n")
        with patch("sieve.cli.run.subprocess.run", return_value=result):
            self.invoke("run", "--save-raw", "--", "go", "build", "private-arg", expected=1)
        self.assertEqual(self.invoke("raw", "last", "--stdout"), result.stdout)
        self.assertEqual(self.invoke("raw", "last", "--stderr"), result.stderr)
        stats = self.invoke("stats", "--json")
        self.assertIn("go build", stats)
        self.assertNotIn("private-arg", stats)
        context = load_run_meta(storage.cache_dir(storage.session_path()))
        self.assertEqual(context["tokens"], json.loads(stats)["tokens"])
        self.assertEqual(summarize([{"context": context}])["tokens"], context["tokens"])

    def test_hook_and_manual_session_identity(self):
        rewritten = rewrite_shell_command("pytest", "conversation")
        value = rewritten.split("--session-id ")[1].split()[0]
        self.assertEqual(storage.session_path(value), storage.session_path("conversation"))

    def test_legacy_and_invalid(self):
        path = storage.session_path()
        path.parent.mkdir(parents=True)
        path.write_text('{"turn": 7}')
        self.assertEqual(storage.load(path).turn, 0)
        explicit = Path("legacy.json")
        explicit.write_text('{"turn": 7}')
        self.assertEqual(storage.load(explicit).turn, 7)
        explicit.write_text("[]")
        self.assertEqual(storage.load(explicit).turn, 0)

    def test_concurrent_processes(self):
        def run(idx):
            msg = f"app.py:{idx}:2: F401 Unused name {idx}"
            child = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "sieve.cli.run",
                    "--",
                    sys.executable,
                    "-c",
                    f"print({msg!r})",
                ],
                env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
                capture_output=True,
                check=True,
                timeout=60,
            )
            self.assertEqual(child.stderr, b"")

        with ThreadPoolExecutor(max_workers=50) as executor:
            list(executor.map(run, range(1, 51)))
        state = storage.load(storage.session_path())
        self.assertEqual(
            (state.turn, len(state.seen_errors), state.token_stats.turns_processed), (50, 50, 50)
        )
