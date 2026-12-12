# Sieve Roadmap

Sieve's promise is simple: **agents see less, but never less than they need.**
Everything on this roadmap serves one of three goals — make that promise
trustworthy in real sessions, cover the tools real projects actually run, and
back the claims with evidence.

Live progress is tracked in the pinned
[roadmap tracking issue (#18)](https://github.com/stzifkas/sieve/issues/18),
with every work item attached as a sub-issue. Contributions welcome — parser
issues in particular are designed to be self-contained.

## v0.2.0 - Session trust and ecosystem coverage

This release combines the first two milestones of [issue #18](https://github.com/stzifkas/sieve/issues/18).

| Issues | Deliverable |
|---|---|
| #1, #3, #4, #5 | Isolated sessions, precise bypasses, concurrent writes and opt-in recovery |
| #2, #6 | MCP tool fidelity and bidirectional forwarding |
| #7, #8 | Token measurements and session statistics |
| #9-#13 | Ruff, Jest, Vitest, Go, Rust and JS package installers |
| #14 | Cross-platform tests and mypy |

## v0.3 - Evidence and release automation

The fixture-corpus numbers are methodologically clean but small; the
SWE-bench pilot is directional (N=4). Before claiming "saves X% at no
resolve-rate cost" in anything louder than a README caveat:

- Scale the paired SWE-bench Lite run to a meaningful N.
- Expand fixture coverage for the thin categories (mypy N=2, eslint N=1).
- Publish reproducible results with manifests and harness versions pinned.

- Automate PyPI publishing with trusted publishing on release tags (#15).

## v0.4 - Zoomable tool output

Use the opt-in raw cache to map stable item IDs to captured output blocks.
Expose `sieve expand <id>` for individual failures and diagnostics (#19).

## v0.5+ — Horizons

Scope expansion, deliberately sequenced after the trust and coverage work:
these change what Sieve *is* — from "output shrinker" to the deterministic
context layer between agents and their tools. Sieve's defensible asset is not
compression; it's deterministic parsing into structured items, a session-level
memory of what the model has already seen, and cross-turn deltas. Everything
here deepens those primitives, widens distribution, or builds retention.

**New DX primitives**

- **File-read dedup.** Re-read files are among the largest observation-token
  sinks, and the primitive (`SessionState.read_files`) already exists unused
  in the codebase: answer repeat reads with "unchanged since turn N" or a
  diff against what the model last saw.
- **Budget-aware adaptive verbosity.** Verbosity as a policy function of
  repeat count and remaining context budget. This is also the positioning
  move against harness-native compaction: deterministic, inspectable,
  unit-testable degradation — nothing paraphrased by a model.

**Distribution wedges**

- **`sieve-action`.** A GitHub Action posting compressed CI-failure summaries
  as PR comments — valuable to humans and CI-repair agents alike, and every
  comment is an advertisement with a built-in proof point.
- **Framework adapters.** Idiomatic glue for the Claude Agent SDK, OpenAI
  Agents SDK, LangGraph, OpenHands, and Aider: one adapter ships Sieve to
  every app built on that framework.
- **Harness breadth.** Gemini CLI, Codex CLI, Copilot CLI, Zed — each hook
  adapter is small and widens the "works with your stack" claim.

**Enterprise & delight**

- **Secret/PII redaction.** Sieve already sits at the choke point between
  tools and the model; a deterministic scrubbing pass turns "compression
  middleware" into "context hygiene middleware" — the first thing an
  enterprise security review asks about.
- **Flaky-test detection.** The delta engine already sees pass/fail flips
  across turns; surfacing "likely flaky, don't chase it" prevents the most
  expensive agent failure mode (debugging nondeterminism for 20 turns).
- **Next-wave parsers.** Where agents are going, not just where they are:
  terraform plan, kubectl, Playwright/Cypress, docker build, Gradle/Maven —
  plus streaming compression for long-running builds as the prerequisite.

## Ongoing

- A demo recording and an `examples/` directory.
- Savings telemetry worth showing a manager (weekly rollups, OTel export) as
  `sieve stats` matures.
- Keep the core dependency-free and the never-larger-than-raw invariant
  intact — both are load-bearing features, not accidents.

## Non-goals

- **Summarizing with an LLM.** Sieve is deterministic parsing, not a second
  model call. Predictable, fast, free, and testable beats occasionally
  smarter.
- **Compressing file reads / arbitrary tool output semantically.** The scope
  is *tool feedback* (tests, type-checkers, linters, builds, installs), where
  structure is known and fidelity is verifiable.
