# Nexus Development Roadmap

This roadmap is based on the current repository and the product goal: help a developer start projects, coordinate coding agents safely, verify changes, and retain useful project knowledge. Phases are ordered by dependency. A phase is complete only when its exit criteria are met and the corresponding changes are committed.

## Phase 0 — Safe, truthful execution (complete)

**Current foundation:** Typer CLI, agent adapters, Warden policy engine, mission planner, swarm runner, LLM integrations, and pytest suites exist. Warden has allow/deny/approval states, but earlier execution paths treated approval as permission, and a fallback wrote model output directly to disk.

**Work:** Require explicit approval for approval-required actions; gate agent command and source-write capabilities; remove direct model-to-file writes; report blocked, unavailable, and failed execution as failure; add regression coverage.

**Exit criteria:** Declined or denied actions never invoke an agent; no agent execution proceeds after an approval-required result without a user decision; direct LLM file writes are unavailable; swarm result status reflects actual outcomes.

**Boundary:** Agent CLIs may have internal powers that Nexus cannot intercept action-by-action. This phase gates invocation and reports that limitation; OS-level process isolation remains future work.

## Phase 1 — Durable missions and recovery (in progress)

### 1A — Persistent mission history (implemented)

Persist plans, step state, status, results, timestamps, and an append-only event history in a project-local SQLite database. Expose `nexus missions` and `nexus mission-show <id>` so plans and completed/failed work remain inspectable across CLI runs.

### 1B — Safe recovery controls (in progress)

Add resume with explicit handling for a process that stopped while an agent was running. A potentially side-effecting interrupted step must be reconciled before it is retried; never replay it silently. Current CLI requires `--retry-interrupted` for in-flight work and `--retry-failed` for failed steps. Pause/cancel controls remain future work.

**Exit criteria:** A mission can resume after process termination without replaying completed steps, ambiguous in-flight work is clearly surfaced, and its state can be reconstructed from project data.

## Phase 2 — Agent contracts and routing

Define stable adapter contracts for invocation, capabilities, cancellation, timeouts, and structured results. Validate agent names and plans, test adapters against fake executables, and route only to available agents that support the required task mode.

**Exit criteria:** Each adapter passes the same contract suite; failures are explicit; unavailable agents are not reported as completed work.

## Phase 3 — Verification and review

Capture actual diffs and run project-configured checks. Make reviews cite concrete files/lines. Represent unavailable checks and reviews as such, never as approval. Add optional security and dependency checks.

**Exit criteria:** Completion summaries tie each claim to a diff, command result, or review finding; missing evidence cannot produce a green result.

## Phase 4 — Guided project creation

Add a project brief, clarification flow, architecture proposal, milestones, and maintained starter templates for a deliberately small set of stacks. Show planned files and setup commands before applying them. Keep generated work in a new project directory and initialize project context and documentation.

**Exit criteria:** A user can create a starter project from a brief, understand its chosen structure, run its documented checks, and resume the setup mission.

## Phase 5 — Researcher and learning library

Allow the user to configure trusted sources such as official documentation, release notes, and security advisories. Save findings with URLs, dates, topics, and relevance. Have the researcher propose updates to guidance or templates for review; never silently rewrite policy or existing projects.

**Exit criteria:** Every accepted recommendation is source-linked, reviewable, versioned, and reversible; research storage is separate from project-specific decisions.

## Phase 6 — Developer dashboard and integrations

Add a local dashboard for projects, missions, approvals, diffs, checks, research proposals, and history. Improve GitHub, Docker, and CI integrations through explicit workflow boundaries and per-action approvals.

**Exit criteria:** A developer can inspect and control active project work without relying on terminal scrollback, while CLI workflows remain fully supported.

## Delivery practice

- Implement phases in dependency order and use one focused commit per completed phase.
- Preserve existing user changes; do not mix unrelated work into a phase commit.
- Run the tests relevant to a phase and record the result in its handoff notes.
- Pull remote changes before starting only when the working tree and branch state make the operation safe; never discard local work to resolve divergence.
