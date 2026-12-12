"""Execute a subprocess and emit compressed agent-facing output.

Exposed as the ``sieve-run`` console script and as ``sieve run -- ...``.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

from sieve import CompressSession, storage
from sieve.core import RawExecution
from sieve.stats import ESTIMATE, command_name, count_tokens
from sieve.storage import load as _load_session_state
from sieve.storage import save as _save_session_state

USAGE = (
    "usage: sieve-run [--no-sieve] [--save-raw] [--save-raw-dir DIR] "
    "[--session-file PATH] [--session-id ID] [--encoding NAME] -- <command> [args...]"
)


def _parse_argv(argv: list[str]) -> tuple[argparse.Namespace, list[str]]:
    if argv in (["--help"], ["-h"]):
        print(USAGE)
        raise SystemExit(0)
    if "--" not in argv:
        print(USAGE, file=sys.stderr)
        raise SystemExit(2)
    sep = argv.index("--")
    pre, post = argv[:sep], argv[sep + 1 :]
    if not post:
        print(USAGE, file=sys.stderr)
        raise SystemExit(2)

    p = argparse.ArgumentParser(prog="sieve-run", add_help=False)
    p.add_argument("--no-sieve", action="store_true")
    p.add_argument("--save-raw", action="store_true")
    p.add_argument("--save-raw-dir", default="")
    p.add_argument("--session-file", default="")
    p.add_argument("--session-id", default="")
    p.add_argument(
        "--encoding",
        nargs="?",
        const="cl100k_base",
        default=os.environ.get("SIEVE_ENCODING", ESTIMATE),
    )
    opts, rest = p.parse_known_args(pre)
    if rest:
        print(f"sieve-run: unknown arguments before --: {rest}", file=sys.stderr)
        raise SystemExit(2)

    env_save = os.environ.get("SIEVE_SAVE_RAW", "").lower() in ("1", "true", "yes")
    opts.save_raw = bool(opts.save_raw or env_save)
    env_save_raw_dir = os.environ.get("SIEVE_SAVE_RAW_DIR", "").strip()
    if env_save_raw_dir:
        opts.save_raw_dir = env_save_raw_dir
    env_session_file = os.environ.get("SIEVE_SESSION_FILE", "").strip()
    if env_session_file:
        opts.session_file = env_session_file
    env_no_sieve = os.environ.get("SIEVE_NO_SIEVE", "").lower() in ("1", "true", "yes")
    opts.no_sieve = bool(opts.no_sieve or env_no_sieve)
    return opts, post


def _should_passthrough_pytest_error(
    *,
    command_display: str,
    raw_text: str,
    exit_code: int,
) -> bool:
    if exit_code == 0:
        return False
    lower_cmd = command_display.lower()
    if "pytest" not in lower_cmd:
        return False
    error_hints = (
        "ImportError while loading conftest",
        "ModuleNotFoundError:",
        "No module named ",
        "Traceback (most recent call last):",
        "collected 0 items / 1 error",
    )
    return any(hint in raw_text for hint in error_hints)


def _capture(
    directory: Path,
    run_id: str,
    proc: subprocess.CompletedProcess[str],
    args: list[str],
    agent: str,
    raw: str,
    parser: str,
    opts: argparse.Namespace,
    delta: bool,
    dedup: bool,
) -> None:
    meta = {
        "command": " ".join(args),
        "argv": args,
        "exit_code": proc.returncode,
        "cwd": str(Path.cwd()),
        "mode": "baseline" if opts.no_sieve else "sieve",
        "parser": parser,
        "raw_chars": len(raw),
        "agent_chars": len(agent),
        "saved_chars": max(len(raw) - len(agent), 0),
        "delta_hit": delta,
        "dedup_hit": dedup,
        "token_encoding": opts.encoding,
        "raw_tokens": count_tokens(raw, opts.encoding),
        "agent_tokens": count_tokens(agent, opts.encoding),
    }
    for suffix, data in (
        ("stdout.txt", proc.stdout),
        ("stderr.txt", proc.stderr),
        ("agent.txt", agent),
        ("meta.json", json.dumps(meta, indent=2) + "\n"),
    ):
        storage.write_file(directory / f"{run_id}.{suffix}", data)


def _process(
    opts: argparse.Namespace, args: list[str], proc: subprocess.CompletedProcess[str], raw: str
) -> str:
    path = storage.session_path(opts.session_id, opts.session_file)
    storage.cleanup()
    with storage.locked(path):
        state = _load_session_state(path)
        command = shlex.join(args)
        agent, parser, delta, dedup = raw, "passthrough", False, False
        if not opts.no_sieve and not _should_passthrough_pytest_error(
            command_display=command, raw_text=raw, exit_code=proc.returncode
        ):
            session = CompressSession(session_state=state)
            # Account once, after optional recovery hints.
            track = state.track_stats
            state.track_stats = False
            result = session.compress(
                command=command, stdout=proc.stdout, stderr=proc.stderr, exit_code=proc.returncode
            )
            state.track_stats = track
            agent, parser = result.text, result.parsed.tool_type
            delta = bool(result.compressed.metadata.get("delta_hit"))
            dedup = bool(result.compressed.metadata.get("dedup_hit"))
        if opts.save_raw:
            directory = Path(opts.save_raw_dir) if opts.save_raw_dir else storage.cache_dir(path)
            run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ_") + uuid.uuid4().hex[:8]
            selector = ""
            if opts.session_file and not os.getenv("SIEVE_SESSION_FILE"):
                selector = " --session-file " + shlex.quote(opts.session_file)
            elif opts.session_id:
                selector = " --session-id sha256:" + storage.session_key(opts.session_id)
            hint = f"\n[raw: sieve raw {run_id}{selector}]"
            if (
                not opts.save_raw_dir
                and len(agent) * 2 <= len(raw)
                and len(agent + hint) <= len(raw)
            ):
                agent += hint
            _capture(directory, run_id, proc, args, agent, raw, parser, opts, delta, dedup)
            if not opts.save_raw_dir:
                storage.prune(directory)
        if state.track_stats:
            state.token_stats.record(
                raw, agent, command_name(parser, command), opts.encoding, delta, dedup
            )
        _save_session_state(path, state)
        return agent


def main(argv: list[str] | None = None) -> int:
    opts, args = _parse_argv(sys.argv[1:] if argv is None else argv)
    if opts.encoding != ESTIMATE:
        try:
            count_tokens("", opts.encoding)
        except Exception as exc:
            print(f"sieve-run: {exc}. Install agent-sieve[tokens]. Using chars/4.", file=sys.stderr)
            opts.encoding = ESTIMATE
    proc = subprocess.run(args, capture_output=True, text=True, errors="replace")
    raw = RawExecution(" ".join(args), proc.stdout, proc.stderr, proc.returncode).combined_output
    try:
        agent = _process(opts, args, proc, raw)
    except (OSError, ValueError, TypeError) as exc:
        print(f"sieve-run: cannot persist session: {exc}", file=sys.stderr)
        agent = raw
    sys.stdout.write(agent)
    if agent and not agent.endswith("\n"):
        sys.stdout.write("\n")
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
