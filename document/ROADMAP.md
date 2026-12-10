# Nexus Development Roadmap

This roadmap is based on the current repository and the product goal: help a developer start projects, coordinate coding agents safely, verify changes, and retain useful project knowledge. Phases are ordered by dependency. A phase is complete only when its exit criteria are met and the corresponding changes are committed.

## Phase 0 — Safe, truthful execution (complete)

**Current foundation:** Typer CLI, agent adapters, Warden policy engine, mission planner, swarm runner, LLM integrations, and pytest suites exist. Warden has allow/deny/approval states, but earlier execution paths treated approval as permission, and a fallback wrote model output directly to disk.

**Work:** Require explicit approval for approval-required actions; gate agent command and source-write capabilities; remove direct model-to-file writes; report blocked, unavailable, and failed execution as failure; add regression coverage.

**Exit criteria:** Declined or denied actions never invoke an agent; no agent execution proceeds after an approval-required result without a user decision; direct LLM file writes are unavailable; swarm result status reflects actual outcomes.

**Boundary:** Agent CLIs may have internal powers that Nexus cannot intercept action-by-action. This phase gates invocation and reports that limitation; OS-level process isolation remains future work.

## Phase 1 — Durable missions and recovery (complete)

### 1A — Persistent mission history (implemented)

Persist plans, step state, status, results, timestamps, and an append-only event history in a project-local SQLite database. Expose `nexus missions` and `nexus mission-show <id>` so plans and completed/failed work remain inspectable across CLI runs.

### 1B — Safe recovery controls (implemented)

Add resume with explicit handling for a process that stopped while an agent was running. A potentially side-effecting interrupted step must be reconciled before it is retried; never replay it silently. Current CLI requires `--retry-interrupted` for in-flight work and `--retry-failed` for failed steps. Pause/cancel controls remain future work.

**Exit criteria:** A mission can resume after process termination without replaying completed steps, ambiguous in-flight work is clearly surfaced, and its state can be reconstructed from project data.

**Implementation note:** Retry gates exist for failed and interrupted steps. User-requested cancellation is recorded as a failed step and can be retried with `--retry-failed` after inspection.

## Phase 2 — Agent contracts and routing (complete)

Define stable adapter contracts for invocation, capabilities, cancellation, timeouts, and structured results. Validate agent names and plans, test adapters against fake executables, and route only to available agents that support the required task mode.

**Exit criteria:** Each adapter passes the same contract suite; failures are explicit; unavailable agents are not reported as completed work.

## Phase 3 — Verification and review (in progress)

### 3A — Mission-scoped change evidence (implemented)

Capture dirty paths before the first agent runs, report only newly changed files as mission evidence, identify overlap with pre-existing edits, run a whitespace diff check, and block a green result when source changes were expected but cannot be attributed or verified. Persist the evidence in the mission result. Skip peer review when attributable diff evidence is unavailable.

### 3B — Configured project checks (implemented)

Run project-configured argument-list commands through Warden, with explicit timeouts and outcomes. The check file is fingerprinted before agent execution, so agents cannot change the commands and have Nexus run them automatically. Missing or failed checks block a green source-changing mission result.

### 3C — Evidence-linked review (implemented)

Make reviews cite concrete changed files and lines. Exclude unrelated pre-existing local edits from review input and verify the collected diff matches the mission's changed-file evidence. Represent unavailable reviews as such, never as approval.

**Exit criteria:** Completion summaries tie each claim to a diff, command result, or review finding; missing evidence cannot produce a green result.

## Phase 4 — Guided project creation (in progress)

The first slices add a validated and persisted project brief, `nexus project-create` preview/apply flow, a clarification checklist, maintained `python-cli` and `python-api` templates, architecture proposal, initial Nexus context scan, and opt-in local Git initialization (`--git`, no commit). Both generated projects pass their own isolated pytest checks. Preview lists files and setup commands; apply writes only into a new or empty destination and does not run setup commands. The generated installation workflow still needs an online validation run; this environment could not fetch build dependencies. Next: interactive clarification and VCS integration validation.

**Exit criteria:** A user can create a starter project from a brief, understand its chosen structure, run its documented checks, and resume the setup mission.

## Phase 5 — Researcher and learning library (in progress)

Initial workflow implemented: configure trusted HTTPS domains; manually record source-linked findings; or run a bounded provider researcher that selects allowlisted pages, fetches their text, and extracts findings/proposals citing those fetched URLs. Warden gates outbound research, source age is shown, and proposal decisions are append-only audit events. Records are project-local and proposals never silently change templates or policy. Next: durable user-level research across projects, source freshness updates, and asynchronous scheduled learning.

**Exit criteria:** Every accepted recommendation is source-linked, reviewable, versioned, and reversible; research storage is separate from project-specific decisions.

## Phase 6 — Developer dashboard and integrations

Add a local dashboard for projects, missions, approvals, diffs, checks, research proposals, and history. Improve GitHub, Docker, and CI integrations through explicit workflow boundaries and per-action approvals.

**Exit criteria:** A developer can inspect and control active project work without relying on terminal scrollback, while CLI workflows remain fully supported.

## Delivery practice

- Implement phases in dependency order and use one focused commit per completed phase.
- Preserve existing user changes; do not mix unrelated work into a phase commit.
- Run the tests relevant to a phase and record the result in its handoff notes.
- Pull remote changes before starting only when the working tree and branch state make the operation safe; never discard local work to resolve divergence.
