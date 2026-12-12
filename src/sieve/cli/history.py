from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path

from sieve import storage
from sieve.core import RawExecution
from sieve.stats import TokenStats, add_counts


def register(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    for name in ("session", "raw", "stats"):
        parser = sub.add_parser(name, help=f"Inspect Sieve {name} data.")
        parser.add_argument("--session-id", default="")
        parser.add_argument("--session-file", default="")
        if name == "session":
            parser.add_argument("action", choices=["show", "reset"])
        elif name == "raw":
            parser.add_argument("action", help="list, last, or a run ID")
            streams = parser.add_mutually_exclusive_group()
            streams.add_argument("--stderr", action="store_true")
            streams.add_argument("--stdout", action="store_true")
            parser.add_argument("--save-raw-dir", default=os.getenv("SIEVE_SAVE_RAW_DIR"))
        else:
            parser.add_argument("--json", action="store_true")
            parser.add_argument("--all-sessions", action="store_true")
        parser.set_defaults(handler=handle)


def raw(args: argparse.Namespace, path: Path) -> None:
    folder = Path(args.save_raw_dir) if args.save_raw_dir else storage.cache_dir(path)
    files = storage.bundles(folder)
    if not files:
        raise ValueError("No saved runs here. Enable --save-raw or SIEVE_SAVE_RAW=1.")
    if args.action == "list":
        for meta in files:
            row = json.loads(meta.read_text(encoding="utf-8"))
            print(
                meta.name.removesuffix(".meta.json"),
                row["command"],
                row["parser"],
                row["raw_chars"],
                row["agent_chars"],
            )
        return
    run_id = files[0].name.removesuffix(".meta.json") if args.action == "last" else args.action
    if not any(f.name == run_id + ".meta.json" for f in files):
        raise ValueError("Unknown or expired run. Try sieve raw list.")
    stdout, stderr = [
        (folder / f"{run_id}.{stream}.txt").read_text(encoding="utf-8")
        for stream in ("stdout", "stderr")
    ]
    if args.stdout or args.stderr:
        sys.stdout.write(stdout if args.stdout else stderr)
    else:
        sys.stdout.write(RawExecution("", stdout, stderr).combined_output)


def stats(args: argparse.Namespace, path: Path) -> None:
    totals = TokenStats()
    paths = list(storage.managed_sessions()) if args.all_sessions else [path]
    for item in paths:
        with storage.locked(item):
            source = storage.load(item).token_stats
        totals.total_raw_chars += source.total_raw_chars
        totals.total_compressed_chars += source.total_compressed_chars
        totals.turns_processed += source.turns_processed
        totals.delta_hits += source.delta_hits
        totals.dedup_hits += source.dedup_hits
        for key, counts in source.tokens.items():
            add_counts(totals.tokens, key, **counts)
        for key, counts in source.commands.items():
            add_counts(totals.commands, key, **counts)
    if args.json:
        print(json.dumps({**asdict(totals), "compression_ratio": totals.compression_ratio}))
        return
    print(
        f"{totals.turns_processed} runs, {totals.delta_hits} delta hits, "
        f"{totals.dedup_hits} dedup hits"
    )
    print(
        f"Characters: {totals.total_raw_chars:,} -> {totals.total_compressed_chars:,}"
        f" ({totals.compression_ratio:.1%} saved)"
    )
    for name, counts in totals.tokens.items():
        label = "estimated chars/4" if name == "chars/4" else name
        print(
            f"Tokens ({label}): {counts['raw']:,} -> {counts['agent']:,}"
            f" ({counts['raw'] - counts['agent']:,} saved)"
        )
    for name, counts in sorted(totals.commands.items(), key=lambda pair: -pair[1]["saved_chars"]):
        print(f"{name}: {counts['saved_chars']:,} chars saved over {counts['runs']} runs")


def handle(args: argparse.Namespace) -> int:
    path = storage.session_path(args.session_id, args.session_file)
    try:
        storage.cleanup()
        if args.command == "stats":
            stats(args, path)
        else:
            with storage.locked(path):
                if args.command == "raw":
                    raw(args, path)
                elif args.action == "reset":
                    if path.exists() and path.parent != storage.ROOT:
                        data = json.loads(path.read_text(encoding="utf-8"))
                        if not isinstance(data, dict) or "turn" not in data:
                            raise ValueError(f"{path} is not a Sieve session")
                    storage.reset(path)
                else:
                    print(f"{path} ({storage.load(path).turn} turns)")
    except (ValueError, KeyError, OSError) as exc:
        print(f"sieve: {exc}", file=sys.stderr)
        return 1
    return 0
