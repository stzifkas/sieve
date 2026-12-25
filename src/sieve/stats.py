from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

ESTIMATE = "chars/4"


@lru_cache(maxsize=8)
def _encoder(name: str) -> Any:
    import tiktoken

    return tiktoken.get_encoding(name)


def count_tokens(text: str, encoding: str = ESTIMATE) -> int:
    if encoding == ESTIMATE:
        return len(text) // 4
    return len(_encoder(encoding).encode_ordinary(text))


def add_counts(totals: dict[str, dict[str, int]], key: str, **counts: int) -> None:
    bucket = totals.setdefault(key, {})
    for name, value in counts.items():
        bucket[name] = bucket.get(name, 0) + value


def command_name(tool: str, command: str) -> str:
    words = command.split()
    if (
        len(words) >= 2
        and words[0] == tool
        and words[1] in {"test", "check", "build", "vet", "install", "i", "ci", "add", "run"}
    ):
        return " ".join(words[:2])
    return tool


@dataclass(slots=True)
class TokenStats:
    total_raw_chars: int = 0
    total_compressed_chars: int = 0
    turns_processed: int = 0
    delta_hits: int = 0
    dedup_hits: int = 0

    tokens: dict[str, dict[str, int]] = field(default_factory=dict)
    commands: dict[str, dict[str, int]] = field(default_factory=dict)

    def record(
        self, raw: str, emitted: str, tool: str, encoding: str, delta: bool, dedup: bool
    ) -> None:
        before, after = count_tokens(raw, encoding), count_tokens(emitted, encoding)
        self.total_raw_chars += len(raw)
        self.total_compressed_chars += len(emitted)
        self.turns_processed += 1
        self.delta_hits += int(delta)
        self.dedup_hits += int(dedup)
        add_counts(self.tokens, encoding, raw=before, agent=after)
        add_counts(self.commands, tool, runs=1, saved_chars=len(raw) - len(emitted))

    @property
    def total_raw_tokens(self) -> int | None:
        return next(iter(self.tokens.values()))["raw"] if len(self.tokens) == 1 else None

    @property
    def total_compressed_tokens(self) -> int | None:
        return next(iter(self.tokens.values()))["agent"] if len(self.tokens) == 1 else None

    @property
    def compression_ratio(self) -> float:
        if self.total_raw_chars == 0:
            return 0.0
        return 1 - self.total_compressed_chars / self.total_raw_chars

    @property
    def estimated_token_savings(self) -> int:
        return (self.total_raw_chars - self.total_compressed_chars) // 4
