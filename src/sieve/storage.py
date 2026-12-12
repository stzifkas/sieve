"""Private on-disk CLI sessions. Locks cover state transitions, never child execution."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import asdict
from pathlib import Path

from sieve.core import ErrorSignature, TestResult
from sieve.session import FileSnapshot, SessionState
from sieve.stats import TokenStats

ROOT = Path(".sieve/sessions")
VERSION = 2


def session_key(identifier: str) -> str:
    if re.fullmatch("sha256:[0-9a-f]{24}", identifier):
        return identifier[7:]
    return hashlib.sha256(identifier.encode()).hexdigest()[:24]


def session_path(identifier: str = "", override: str = "") -> Path:
    explicit = os.getenv("SIEVE_SESSION_FILE") or override
    if explicit:
        return Path(explicit).absolute()
    identifier = identifier or os.getenv("SIEVE_SESSION_ID", "")
    return ROOT / ((session_key(identifier) if identifier else "default") + ".json")


def cache_dir(path: Path) -> Path:
    return path.with_suffix(path.suffix + ".runs")


def write_file(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", dir=path.parent, encoding="utf-8", newline="", delete=False
    ) as handle:
        temp = Path(handle.name)
        try:
            handle.write(text)
            handle.close()
            for attempt in range(6):
                try:
                    temp.replace(path)
                    break
                except PermissionError:
                    if sys.platform != "win32" or attempt == 5:
                        raise
                    time.sleep(0.01 * 2**attempt)
        finally:
            temp.unlink(missing_ok=True)


@contextmanager
def locked(path: Path) -> Iterator[None]:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Bounded set of stable lock files, even as expired session files disappear.
    stripe = session_key(os.path.normcase(path.name))[:2]
    lock = path.parent / f".sieve-{stripe}.lock"
    with lock.open("a+b") as handle:
        if sys.platform == "win32":
            import msvcrt

            deadline = time.monotonic() + 30
            while True:
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                        raise
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"Session lock timed out: {path}") from exc
                    time.sleep(0.01 + (os.getpid() % 13) / 1000)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX)
        yield  # closing the descriptor also releases the lock


def expired(path: Path) -> bool:
    if path.parent != ROOT:
        return False
    try:
        ttl = int(os.getenv("SIEVE_SESSION_TTL", "3600")) if path.stem == "default" else 7 * 86400
        return path.stat().st_mtime < time.time() - max(0, ttl)
    except (FileNotFoundError, ValueError):
        return False


def bundles(directory: Path) -> list[Path]:
    return sorted(directory.glob("*.meta.json"), reverse=True)


def prune(directory: Path, keep: int = 20) -> None:
    if directory.is_symlink():
        return
    for meta in bundles(directory)[keep:]:
        stem = meta.name.removesuffix(".meta.json")
        for suffix in ("meta.json", "agent.txt", "stdout.txt", "stderr.txt"):
            (directory / f"{stem}.{suffix}").unlink(missing_ok=True)


def reset(path: Path) -> None:
    path.unlink(missing_ok=True)
    directory = cache_dir(path)
    prune(directory, 0)
    with suppress(OSError):
        directory.rmdir()


def managed_sessions() -> Iterator[Path]:
    for path in ROOT.glob("*.json"):
        if path.stem == "default" or (
            len(path.stem) == 24 and all(c in "0123456789abcdef" for c in path.stem)
        ):
            yield path


def cleanup() -> None:
    for path in managed_sessions():
        if expired(path):
            with locked(path):
                if expired(path):
                    reset(path)


def load(path: Path) -> SessionState:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("version") != VERSION and (path.parent == ROOT or "version" in data):
            return SessionState()
        state = SessionState(track_stats=bool(data.get("track_stats", True)))
        state.turn = int(data.get("turn", 0))
        state.test_results = {
            item["id"]: TestResult(**item) for item in data.get("test_results", [])
        }
        for key, items in data.get("suites", {}).items():
            state.suites[key] = {item["id"]: TestResult(**item) for item in items}
        state.seen_errors = [ErrorSignature(**item) for item in data.get("seen_errors", [])]
        state.read_files = {
            key: FileSnapshot(**value) for key, value in data.get("read_files", {}).items()
        }
        state.token_stats = TokenStats(**data.get("token_stats", {}))
        return state
    except (FileNotFoundError, ValueError, TypeError, KeyError, AttributeError):
        return SessionState()


def save(path: Path, state: SessionState) -> None:
    payload = {
        "version": VERSION,
        "turn": state.turn,
        "track_stats": state.track_stats,
        "test_results": [t.to_dict() for t in state.test_results.values()],
        "suites": {k: [t.to_dict() for t in v.values()] for k, v in state.suites.items()},
        "seen_errors": [asdict(item) for item in state.seen_errors],
        "read_files": {k: asdict(v) for k, v in state.read_files.items()},
        "token_stats": asdict(state.token_stats),
    }
    write_file(path, json.dumps(payload) + "\n")
