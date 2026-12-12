# Sieve

[![CI](https://github.com/stzifkas/sieve/actions/workflows/ci.yml/badge.svg)](https://github.com/stzifkas/sieve/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)

Transparent feedback compression middleware for LLM coding agents. Sieve sits between an agent and its tools, parsing tool output and emitting a compact form before it enters the conversation context.

83.9% of tokens in coding-agent trajectories are tool observations (JetBrains, NeurIPS 2025). Most of those are re-read on every subsequent turn. Sieve targets that bloat by parsing — not truncating — the output of common dev tools, then diffing against prior turns so the agent only sees what changed.

Full design in [`docs/agent-compress-specs.md`](docs/agent-compress-specs.md). Where this is headed: [ROADMAP.md](ROADMAP.md) — parser contributions are the easiest entry point ([good first issues](https://github.com/stzifkas/sieve/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22)).

## What's in the box

| | |
|--|--|
| Parsers | pytest, traceback, mypy, Ruff, tsc, ESLint, gcc/clang, Jest, Vitest, Go, Cargo, pip, npm, yarn, pnpm, generic fallback |
| Output formats | plain, structured (JSON), XML, minimal |
| Integrations | MCP proxy, SWE-bench Lite paired Cursor / Codex runners |
| Dependencies | Python 3.11+ with optional `mcp` and `tokens` extras |

## Measured compression

The expanded corpus adds 40 parser cases to the original 22 fixtures.
These measurements use plain output and tiktoken 0.14.0 with `cl100k_base`.

| Corpus | Raw chars | Output chars | Chars saved | Raw tokens | Output tokens | Tokens saved |
|---|---:|---:|---:|---:|---:|---:|
| Original 22 | 30,794 | 5,896 | 80.9% | 8,906 | 1,690 | 81.0% |
| All 62 | 37,160 | 9,443 | 74.6% | 10,972 | 2,812 | 74.4% |
| Repeated pytest failure, 5 turns | 9,090 | 1,249 | 86.3% | 1,825 | 343 | 81.2% |

The expanded set includes short diagnostics and uncertain output where
passthrough preserves details. Use the original corpus for comparisons with
v0.1.0. Fixture counts include the input files' trailing newlines.

```bash
uv run --extra tokens sieve-run -- python -m benchmarks.run --encoding cl100k_base
uv run --extra tokens sieve-run -- python -m benchmarks.run --legacy --encoding cl100k_base
```

A 5-turn delta scenario where the same pytest failure repeats compresses to **86.3%** cumulative — turn 1 is 297 chars, turns 2-5 collapse to 238 chars each ("PYTEST DELTA: unchanged" + still-failing nodeids).

The compressor enforces a never-larger-than-raw invariant on its default `plain` output: on inputs already smaller than the framing overhead (mypy clean output, ESLint with terse messages, etc.) it passes the raw text through unchanged. The low ratios on those categories aren't a bug — there's nothing to compress; the structured items are still extracted and used for cross-turn delta dedup. (The `structured` and `xml` formats wrap the result in a JSON/XML envelope, so on tiny inputs the framed output can exceed the raw size — they trade bytes for machine-readability.)

### End-to-end agent run (SWE-bench Lite, Cursor Composer-2)

Paired baseline-vs-sieve trial with **Cursor CLI / Composer-2**, scored by the official `swebench.harness.run_evaluation` Docker harness.

|                              | baseline | sieve  |
|------------------------------|---------:|-------:|
| instances scored             | 4        | 4      |
| resolved                     | 2        | 2      |
| resolve rate (of scored)     | 50.0%    | 50.0%  |
| patch chars                  | 21,242   | 19,956 |
| **agent-facing chars**       | 47,688   | **11,613** |
| raw chars                    | 47,688   | 40,416 |
| **compression ratio**        | 0%       | **71.3%** |

Both profiles resolved 2 of 4 scored instances. Agent-facing context fell by 75.6% in this small pilot. Four cases cannot establish a general effect on resolve rate. To reproduce the pilot, run the following commands.

```bash
bash scripts/run_cursor_swe_bench_profiles.sh --resume \
  --eval-with-harness --harness-namespace none
PYTHONPATH=src python3 -m benchmarks.swe_bench_compare \
  --baseline artifacts/cursor-swe-bench-lite.baseline.jsonl \
  --sieve    artifacts/cursor-swe-bench-lite.sieve.jsonl
```

### CI-Repair-Bench (noisy-logs benchmark)

[**CI-Repair-Bench**](https://arxiv.org/abs/2604.27148) is built from real GitHub Actions failures (workflow YAML + long logs). We measure observation compression over the [`ci-benchmark-user/ci-repair-bench`](https://huggingface.co/datasets/ci-benchmark-user/ci-repair-bench) dataset; each observation is workflow + flattened logs with the gold diff excluded, so the metric is diagnostic bulk, not patch leakage. For repair scoring use the paper's upstream harness.

```bash
uv sync --group swe-eval   # datasets
uv run python -m benchmarks.ci_repair_bench --compare --json   # all 567 rows
```

## Installation

The library has no runtime dependencies:

```bash
pip install agent-sieve            # library + `sieve` / `sieve-run` CLIs
pip install 'agent-sieve[mcp]'     # add the MCP proxy
pip install 'agent-sieve[tokens]'  # add exact token counting
```

After install, wire the hooks into your agent harness:

```bash
sieve config claude --write        # Claude Code PreToolUse (Bash) hook
sieve config cursor --write        # Cursor preToolUse (Shell) hook
sieve config claude --status       # check what's installed
```

Both `config` commands print a dry-run preview by default; add `--write` to apply
(a `.sieve.bak` backup is made first) and `--uninstall` to remove.

## Quick start

```bash
sieve run -- pytest tests/
sieve run --save-raw -- cargo test
sieve raw list
sieve raw last
sieve raw last --stderr
sieve stats
sieve stats --all-sessions --json
sieve session show
```

### What the hooks wrap

| Family | Explicit commands | Output retained |
|---|---|---|
| Python | `pytest`, `mypy`, `ruff check`, `pip install` | Test failures, assertions, diagnostics and installation errors |
| JavaScript | `jest`, `vitest run`, `vitest --run`, `tsc`, `eslint` and their `npx` forms | Suite names, source locations, assertion differences and diagnostics |
| Go | `go test`, `go build`, `go vet` | Package names, failed tests, panic frames and compiler messages |
| Rust | `cargo test`, `cargo build`, `cargo check` | Panic details, compiler codes, labels and help |
| Packages | `npm install`, `npm i`, `npm ci`, `yarn` or `pnpm` with `install` or `add` | Package counts and dependency, build or network errors |

The hooks skip generic scripts such as `npm test`, watch mode, machine-readable
reporters and shell pipelines. Append `# sieve:raw` to bypass a single command.
An exact unquoted `--raw` also bypasses wrapping and reaches the underlying tool.
Use it only if the tool accepts that flag. Flags like `--raw-data` stay wrapped.
`SIEVE_NO_SIEVE=1` disables compression.

### Sessions and recovery

The hooks use Claude Code's session ID or Cursor's conversation ID. Manual runs
can select the same ID with `--session-id ID` or `SIEVE_SESSION_ID`. Reuse
the selector with `raw`, `session` and `stats`. Inside a hooked session the
hooks supply it automatically. `sieve session reset` clears the selected state
and its managed raw history. `sieve stats --all-sessions` covers managed
sessions in the current working directory.

Sieve stores state in `.sieve/sessions/`. Without an ID, commands in the same
directory share history for one hour of inactivity. Set `SIEVE_SESSION_TTL`
in seconds to change that timeout. Identified sessions expire after seven
inactive days. Cleanup runs on subsequent CLI use. Parallel runs update history
in completion order. Deltas compare the same test command within one session.

**Upgrading from v0.1.0.** Automatic sessions start fresh. The old
`.sieve/session.json` remains untouched. `--session-file PATH` or
`SIEVE_SESSION_FILE` selects an explicit, non-expiring file instead. Existing
counters are read, and test baselines are established per invocation on first use.
Keep `.sieve/` out of version control. Even with raw capture off, session data
can include file names, failure details and assertions.

**Raw capture is off by default.** Enable it with `--save-raw` or
`SIEVE_SAVE_RAW=1`. Sieve keeps the latest 20 captures per managed cache.
Retrieve an earlier run with `sieve raw RUN_ID`. The default view combines
stdout and stderr as the compressor saw them. `--stdout` and `--stderr`
return the individual text streams. Retrieval never runs the command again.

Captured logs and command arguments may contain secrets. Protect the working
directory. Explicit `--save-raw-dir DIR` or `SIEVE_SAVE_RAW_DIR` exports are
unbounded for benchmark compatibility. Use the same directory option with
`sieve raw` and manage export retention yourself.

### Counting tokens

`sieve stats` reports character savings, estimated tokens, repeated results
and savings by tool. The default estimate uses four characters per token.
Install the tokens extra and use `sieve run --encoding cl100k_base -- pytest`
or set `SIEVE_ENCODING=cl100k_base` for hooks. The first use may download the
encoding vocabulary. The CLI warns and uses estimates if loading fails.
Reports keep each encoding separate and exclude old rows without token counts
from token totals. The Python API accepts `CompressConfig(token_encoding="cl100k_base")`.
Token counts cover tool text and exclude message framing and billing overhead.

### SWE-bench Lite (paired baseline-vs-sieve trials)

Wraps the official `swebench.harness.run_evaluation` Docker harness. The paired runner builds each instance's `harness-container`, mounts the workspace at `/testbed`, runs the agent, and emits a `predictions.jsonl` per profile. The harness then rewrites each row with the authoritative `resolved` value.

```bash
uv sync --group swe-eval

bash scripts/run_cursor_swe_bench_profiles.sh \
  --manifest benchmarks/manifests/lite_smoke.jsonl \
  --resume --eval-with-harness --harness-namespace none

PYTHONPATH=src python3 -m benchmarks.swe_bench_compare \
  --baseline artifacts/cursor-swe-bench-lite.baseline.jsonl \
  --sieve    artifacts/cursor-swe-bench-lite.sieve.jsonl
```

Notes:
- `--harness-namespace none` reuses locally-built `sweb.eval.x86_64.<id>:latest` images instead of pulling `swebench/...` from Docker Hub.
- The runner deletes per-instance images and workspaces after each row, and passes `--clean True --cache_level base` to the harness. Pass `--keep-images` / `--keep-workspaces` to retain them.
- Swap `cursor` for `codex` in the script name to use the Codex CLI agent instead.
- The trajectory-only variant (`benchmarks.swe_bench_lite`, replays `*.traj` files for token counts without re-running tests) is still available; it does not run the harness.

`benchmarks.swe_bench_compare` reports three resolve-rate views: overall (`resolved / instances`), of-scored (`resolved / scored`), and scored-rate (`scored / instances`).

## Usage

### Direct compression

```python
from sieve import CompressSession

session = CompressSession()
result = session.compress(
    command="pytest tests/",
    stdout=raw_stdout,
    stderr=raw_stderr,
    exit_code=1,
)
print(result.text)              # send this to the LLM
print(result.stats.compression_ratio)
```

`CompressSession` keeps state across calls, so the second `compress(...)` for the same test suite emits a delta against the first.

### Decorator wrapper

```python
import subprocess
from sieve import wrap_tool

@wrap_tool
def run_bash(command: str) -> tuple[str, str, int]:
    p = subprocess.run(command, shell=True, capture_output=True, text=True)
    return p.stdout, p.stderr, p.returncode
```

`run_bash(...)` now returns the compressed string. Session state is held by the decorator.

### Configuration

```python
from sieve import CompressConfig, CompressSession, OutputFormat

session = CompressSession(CompressConfig(
    format=OutputFormat.STRUCTURED,   # plain | structured | xml | minimal
    delta_mode=True,
    include_pattern_hints=True,
    max_raw_lines=50,
))
```

### MCP proxy (no application code changes)

The stdio proxy relays MCP requests and notifications in both directions,
including pagination, resources, prompts, subscriptions and cancellation.
It preserves `isError`, `structuredContent`, annotations and non-text blocks.
Only tool result text is compressed. A proxy process holds one in-memory
session and announces its own server name. The optional SDK range is
`mcp>=1.26,<2`.

Install the optional dep:

```bash
pip install 'agent-sieve[mcp]'
```

Configure your MCP client (Claude Desktop, Cursor, Continue, etc.) to launch the proxy in place of the upstream. Example wrapping the official **`server-everything`** demo server (`npx` downloads it on first run):

```jsonc
// Claude Desktop's mcp_servers config / Cursor .cursor/mcp.json
{
  "mcpServers": {
    "sieve-demo": {
      "command": "python",
      "args": [
        "-m", "sieve.integrations.mcp",
        "--",
        "npx", "-y", "@modelcontextprotocol/server-everything"
      ]
    }
  }
}
```

Use whatever upstream you already rely on (e.g. **`@modelcontextprotocol/server-filesystem`** with the paths your client expects); there is **no** published `@modelcontextprotocol/server-bash` on npm.

That's the entire integration: the agent sees the same upstream tools, but every `TextContent` result has been compressed.

For non-shell tools, the proxy uses the tool name as the parser-router hint; for shell-like tools that take a `command` / `cmd` / `shellCommand` argument, the actual command string is forwarded so parser detection (pytest, mypy, etc.) works correctly.

## What it looks like

*Illustrative example (hand-written to show the shape of the transform, not a captured fixture):*

Raw pytest run with two failures (1,818 chars):

```
============================= test session starts ==============================
platform linux -- Python 3.12.0, pytest-8.1.1, pluggy-1.4.0
... [40 lines of header + per-test output] ...
=================================== FAILURES ===================================
________________________________ test_user_update ________________________________
    def test_user_update(self):
        ...
>       assert response.status_code == 200
E       AssertionError: assert 403 == 200
tests/test_views.py:89: AssertionError
... [equivalent block for test_user_delete] ...
=========================== short test summary info ============================
FAILED tests/test_views.py::TestUserViewSet::test_user_update - AssertionError
FAILED tests/test_views.py::TestUserViewSet::test_user_delete - AssertionError
========================= 2 failed, 140 passed, 0 warnings ====================
```

After Sieve (297 chars, 83.7% reduction):

```
PYTEST: 2 failed, 140 passed (142 total)
FAIL tests/test_views.py::TestUserViewSet::test_user_update (test_views.py:89)
  expected 200, got 403
FAIL tests/test_views.py::TestUserViewSet::test_user_delete (test_views.py:102)
  expected 204, got 403
Pattern: All failures return 403 in test_views.py
```

On the next turn, the agent fixes `test_user_update` and re-runs:

```
PYTEST DELTA (turn 2)
PASS tests/test_views.py::TestUserViewSet::test_user_update now passes
STILL FAIL tests/test_views.py::TestUserViewSet::test_user_delete (line 102) - expected 204, got 403
Result: 1 failed, 141 passed (142 total)
```
