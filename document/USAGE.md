# Nexus — Usage Guide

> One CLI. One shared context. Every AI coding agent you already have.

---

## Installation

From the project root:

```powershell
pip install -e .
```

Verify:

```powershell
nexus --help
```

---

## The Two Ways to Use Nexus

### 1. One-shot (direct subcommand)

```powershell
nexus <command> [args]
```

### 2. Interactive shell

```powershell
nexus
```

```
NEXUS > <command>
```

Inside the shell, both `agents` and `nexus agents` work equivalently.

---

## Commands

### `nexus init`

Initialises the `.nexus/` folder structure in the current (or specified) directory.
Safe to run multiple times — never overwrites existing files.

```powershell
nexus init                  # initialise current directory
nexus init C:\my-project    # initialise a specific path
```

### `nexus project-create`

Create a starter project from a short brief. The default command previews the file list and setup commands without changing the destination. Add `--apply` to write the preview into a new or empty directory. It refuses non-empty destinations and does not run setup commands.

```powershell
nexus project-create "Tiny Ledger" -d "Track personal expenses from the command line" -o .\tiny-ledger --template python-cli --target-users "People tracking household spending" --feature "Add an expense" --feature "List monthly totals"
nexus project-create "Tiny Ledger API" -d "Expose a small HTTP service" -o .\tiny-ledger-api --template python-api --feature "Health endpoint" --apply
```

The maintained `python-cli` template includes an installable CLI, while `python-api` includes a standard-library HTTP health endpoint and a real ephemeral-port smoke test. Both include `pyproject.toml`, README, `.gitignore`, persisted brief, architecture proposal, an initial Nexus project context scan, and a pytest check. Each generated test suite runs successfully without external runtime packages. Nexus does not install dependencies. Add `--git` with `--apply` to initialize a local repository; it creates no commit and refuses to nest inside an existing worktree.

### Research library (initial local workflow)

Configure trusted domains and record findings manually, or ask the bounded researcher to select trusted pages and extract source-cited findings. `research-topic` requires Warden network approval, fetches at most five HTTPS pages from the allowlist, caps each page at 1 MB and its provider excerpt at 12,000 characters, and stores findings/proposals separately for review. It does not crawl the open web. Records live in `.nexus/research/records/` and the domain allowlist lives in `.nexus/research/trusted-sources.json`.

```powershell
nexus research-sources docs.python.org python.org
nexus research-topic "How should a Python CLI isolate development dependencies?" --path .
nexus research-add --url https://docs.python.org/3/library/venv.html --title "Python virtual environments" --summary "Virtual environments isolate project dependencies." --topic python --relevance "Starter setup guidance" --path .
nexus research-list --path .
```

An optional proposal can be attached with `--proposal-title`, `--proposal`, and `--rationale` together. Review it with `nexus research-proposal <proposal-id> accepted` or `rejected`. Acceptance records the decision only; it never changes templates or policy automatically.

Creates:
```
.nexus/
├── project/
│   ├── context.json        ← populated by nexus scan (Phase 3)
│   ├── architecture.md
│   └── conventions.md
├── tasks/                  ← task artifacts written here by agents
├── memory/
│   ├── decisions.jsonl     ← append-only decision log
│   ├── agent-handoffs.jsonl
│   └── events.jsonl        ← full audit trail
└── config/
    ├── agents.json         ← which agents are enabled
    ├── router.json         ← routing rules (editable)
    ├── permissions.json    ← Warden capability profiles
    ├── checks.json         ← approved project verification commands
    └── daemon.json         ← background watcher config
```

Mission history is stored in the ignored local database `.nexus/missions.sqlite3`.
It is project-local and is not committed with source code.

---

### `nexus agents`

Lists all configured agents with **live status** and version.

```powershell
nexus agents
```

```
╭─────────────────┬─────────┬────────┬───────────────────┬───────────────────────────────────────╮
│ Agent           │ Command │ Status │ Version           │ Note                                  │
├─────────────────┼─────────┼────────┼───────────────────┼───────────────────────────────────────┤
│ Codex CLI       │ codex   │ ready  │ codex-cli 0.147.0 │ OpenAI Codex CLI — free tier          │
│ Antigravity CLI │ agy     │ ready  │ 1.1.11            │ Google Antigravity CLI — free preview │
│ Kiro            │ kiro    │ ready  │ 1.0.212           │ AWS Kiro — free tier                  │
│ Cursor          │ cursor  │ ready  │ 3.15.6            │ Cursor — free Hobby tier              │
╰─────────────────┴─────────┴────────┴───────────────────┴───────────────────────────────────────╯
```

**Status values:**
- `ready` — installed and responding
- `installed` — found but didn't respond as expected
- `unreachable` — not found on PATH

---

### `nexus open <agent>`

Launches a named agent or IDE. Non-blocking — returns to the shell immediately.

```powershell
nexus open kiro         # opens Kiro with current directory
nexus open cursor       # opens Cursor with current directory
nexus open codex        # launches Codex CLI
nexus open antigravity  # launches Antigravity CLI
```

If the tool isn't installed, you'll get a clear error with the install command.

---

## Agent Roster (v1 — free only)

| Agent | Command | Headless mode | Terminal access | Context |
|---|---|---|---|---|
| Codex CLI | `codex` | `codex exec "<prompt>"` | ✓ | 200k |
| Antigravity CLI | `agy` | `agy --print "<prompt>"` | ✓ | 1M |
| Kiro | `kiro` | `kiro chat "<prompt>" --mode agent` | — | 128k |
| Cursor | `cursor` | `cursor agent "<prompt>"` | — | 200k |

**Not included (and why):**
- Claude Code — no free tier ($20/month minimum)
- Gemini CLI — retired June 18, 2026 (replaced by Antigravity CLI)

---

## Configuration Files

All config lives in `.nexus/config/` and is plain JSON — edit directly, no recompile needed.

### `agents.json` — enable/disable agents

```json
{
  "agents": [
    { "name": "codex",       "enabled": true,  "executable": "codex" },
    { "name": "antigravity", "enabled": true,  "executable": "agy"   },
    { "name": "kiro",        "enabled": true,  "executable": "kiro"  },
    { "name": "cursor",      "enabled": false, "executable": "cursor" }
  ]
}
```

### `router.json` — routing rules (who handles what)

```json
{
  "rules": [
    {
      "task_type": "backend_coding",
      "signals": ["api", "backend", "database", "server", "endpoint"],
      "preferred_agents": ["codex", "antigravity"]
    }
  ],
  "default_agent": "codex",
  "fallback_on_unavailable": true
}
```

Signal matching is keyword-based in v1. Edit freely — changes take effect immediately.

### `permissions.json` — Warden capability profiles

```json
{
  "codex": {
    "read_source":      "allow",
    "write_source":     "approval",
    "execute_commands": "approval",
    "git_push":         "approval",
    "delete_files":     "approval",
    "network":          "deny"
  }
}
```

### `checks.json` — project verification commands

Nexus runs these checks after a source-changing mission. Each command is an argument list; shell command strings are not accepted. Warden asks before running checks unless `nexus` has an explicit `execute_commands: allow` permission. The file must exist before a mission starts, so an agent cannot add a command and cause Nexus to run it during that same mission.

```json
{
  "checks": [
    {
      "name": "tests",
      "command": ["python", "-m", "pytest", "-q"],
      "timeout_seconds": 300
    }
  ]
}
```

Set `checks` to an empty array until the project has a check command. A source-changing mission with no configured checks will remain unverified.

Values: `allow` / `deny` / `approval`. All agents ship conservative by default.

---

## Interactive Shell — Full Command Reference

Inside `NEXUS >`:

| Command | What it does |
|---|---|
| `init [path]` | Initialise .nexus/ here or at path |
| `agents` | Live agent status table |
| `open <agent>` | Launch an agent |
| `help` | Show command list |
| `exit` / `quit` | Leave the shell |

Both `agents` and `nexus agents` work — prefix is optional.

---

## Easter Eggs

Because every good CLI deserves a few.

Try these inside the interactive shell (`nexus` then `NEXUS >`):

| Command | What happens |
|---|---|
| `hello` | Nexus says hi |
| `roast` | One of the agents gets roasted |
| `fortune` | Developer fortune cookie |
| `haiku` | A haiku about AI coding |
| `matrix` | Boot sequence |
| `sudo` | Warden has thoughts |
| `rm -rf` | Also Warden has thoughts |
| `why` | The real reason Nexus exists |
| `zen` | The guiding principle |
| `42` | You know |
| `coffee` | ☕ |
| `flip` | (╯°□°）╯︵ ┻━┻ |

---

## Build Phases

Current mission planning and history commands:

```powershell
nexus mission "Build a notes CLI"       # plan and save a mission
nexus missions                           # list saved missions
nexus mission-show mission-<id>          # inspect plan, progress, and event count
nexus swarm "Add a health endpoint"      # plan and execute; persist step transitions
nexus mission-resume mission-<id>        # resume pending steps
nexus mission-resume mission-<id> --retry-failed
nexus mission-resume mission-<id> --retry-interrupted
```

Mission snapshots and transitions are stored in SQLite; each transition appends the step state and output summary so history survives later updates. Resume skips completed steps. Failed steps require `--retry-failed`; interrupted in-flight steps require `--retry-interrupted` because they may have changed files before the process stopped. Pause and cancel controls are still being built.

See [ROADMAP.md](ROADMAP.md) for the phases and their exit criteria.

Current product status:

| Phase | Status | Commands |
|---|---|---|
| Phase 0 — Safe execution | ✅ Complete | Warden-gated agent invocations |
| Phase 1 — Durable missions and recovery | ✅ Complete | `mission`, `missions`, `mission-show`, `mission-resume`, `swarm` |
| Phase 2 — Agent contracts and routing | ✅ Complete | `swarm` |
| Phase 3 — Verification and review | 🚧 In progress | mission evidence, configured checks, evidence-linked peer review |
| Phase 4 — Guided project creation | 🚧 In progress | `project-create` preview/apply with `python-cli` template |
| Phase 5 — Researcher and learning library | 🗺️ Planned | source-linked research proposals |
| Phase 6 — Developer dashboard and integrations | 🗺️ Planned | local dashboard and workflow integrations |
| Later phases | Planned | See roadmap |

---

## Running Tests

```powershell
# All tests
python -m pytest tests/ -v

# Phase-specific
python -m pytest tests/test_phase1.py -v
python -m pytest tests/test_phase2.py -v
```

Run `python -m pytest tests/ -q` for the current test count and result.

---

## Project Structure

```
Project_Nexus/
├── document/               ← specs, ADRs, architecture, this file
├── src/
│   └── nexus/
│       ├── agents/         ← one adapter file per agent (Codex, Antigravity, Kiro, Cursor)
│       │   ├── base.py     ← Agent base class + real execution pipeline + PATH resolver
│       │   ├── codex.py
│       │   ├── antigravity.py
│       │   ├── kiro.py
│       │   └── cursor.py
│       ├── cli/
│       │   └── main.py     ← all 20+ CLI commands + interactive shell + Groq AI router
│       ├── core/
│       │   ├── scaffold.py ← nexus init logic
│       │   ├── memory.py   ← append-only JSONL memory store
│       │   ├── missions.py ← SQLite mission state + append-only event history
│       │   ├── github.py   ← gh CLI issue/PR integration
│       │   ├── docker.py   ← docker container status
│       │   ├── diagnostics.py ← cross-source root cause diagnostics engine
│       │   ├── intelligence/ ← project scanner, health checks, status/explain
│       │   ├── warden/     ← security policy engine, session approvals, audit trail
│       │   ├── router/     ← Groq LLM natural language intent router
│       │   ├── planner/    ← mission plan decomposition engine
│       │   ├── review/     ← cross-agent git diff peer reviewer
│       │   └── swarm/      ← multi-agent swarm orchestrator with live Rich progress
│       └── models/         ← Pydantic schemas (Task, AgentResult, MissionPlan, Warden, etc.)
├── tests/
│   ├── test_phase1.py
│   ├── test_phase2.py
│   ├── test_phase3.py
│   ├── test_phase4.py
│   ├── test_phase5.py
│   └── test_phase6.py
└── pyproject.toml
```

---

*Last updated: 2026-12-10.*
