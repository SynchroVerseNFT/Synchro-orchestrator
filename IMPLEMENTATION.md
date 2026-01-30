# Implementation

This document defines the *exact* runtime design for the tmux-based orchestrator.

## Goals
1. Run from the user’s desktop terminal (CLI entrypoint).
2. Accept instructions from CLI and/or Slack.
3. Spawn multiple Codex CLI agents in separate tmux windows.
4. Persist progress/state to disk so runs can be resumed after crashes.
5. Minimize human-in-loop decisions, requiring approval only for risky actions.
6. Implement a self-evolution loop: write directory-specific skills for Claude and guidance for Codex.
7. Escalate to online context fetching when tests fail more than once.

---

## High-level architecture

### Supervisor (orchestrator brain)
- Runs as a long-lived process (can be a tmux window and/or service).
- Produces:
  - `plan.json` (task graph)
  - `registry.json` (agent sessions, task statuses)
  - `events.ndjson` (append-only event log)
  - `progress/*.md` (human-readable summaries)
- Spawns and monitors Codex worker windows via tmux.

### Workers (Codex CLI)
- Each worker is a tmux window.
- Each worker reads a task spec (JSON) and runs:
  - code changes, tests, formatting, etc.
- Workers emit structured output (JSON) and append events.

### Slack integration
- A Socket Mode Slack bot can:
  - start runs
  - show status
  - request approvals (rare)
  - stream progress summaries

---

## Run state model

Run root:
```
.orchestrator/runs/<run_id>/
  run.yaml                # immutable run metadata (instruction, repo, start time)
  plan.json               # task graph
  registry.json           # agent windows + statuses
  events.ndjson           # append-only event stream
  approvals.md            # approvals + rationale
  progress/               # summaries (rewritten frequently)
  logs/                   # raw logs from supervisor/workers
  artifacts/              # research summaries, patch bundles, etc.
```

### NDJSON events
Each event is a single JSON object per line, e.g.
```json
{"ts":"2026-01-30T14:05:22-05:00","run_id":"...","actor":"supervisor","event":"plan_created","data":{"tasks":7}}
```

---

## State machine

### Supervisor phases
1. `INIT` → create run folder + write `run.yaml`
2. `PLAN` → generate plan + registry
3. `SPAWN` → open tmux session + worker windows
4. `EXECUTE` → supervise workers, read outputs, merge results
5. `VERIFY` → run acceptance tests
6. `EVOLVE` → write skills/guidance updates
7. `DONE` or `FAILED`

All transitions are persisted to disk via `progress/supervisor.md` and `events.ndjson`.

---

## Human-in-loop policy

Only request approval when:
- deleting/mass-moving files
- branch reset / force push
- secrets/auth modifications
- database migrations / destructive changes
- publishing/releasing artifacts

Everything else proceeds automatically under a logged decision.

Approvals are written to:
- `.orchestrator/runs/<run_id>/approvals.md`
- and optionally requested via Slack (button UI is optional; plain “approve” message works)

---

## Self-evolution loop

### Claude skills
Write nested skills where the work happened:

Example:
```
repo/
  .claude/skills/
    directories/
      Plugins/SynchroLLM/
        SKILL_BUILD_AND_TEST.md
```

### Codex guidance
Write to:
```
repo/
  .orchestrator/skills/directories/Plugins/SynchroLLM/SKILL_CODEX_GUIDANCE.md
```

The supervisor injects the relevant per-directory guidance into Codex task prompts.

### When to evolve
- end of successful run
- after repeated failures
- after a manual approval

---

## Test failure escalation rule

- Parse failing test output for a stable signature (test name + top frames).
- If the **same signature** occurs twice:
  - spawn a `research` task using Codex with `--search`
  - write findings to `artifacts/research.md`
  - create a follow-up fix task that includes the research summary

---

## Local Memory System

### Overview
The memory system provides persistent cross-run context for the supervisor and workers.
All data is stored locally in SQLite at `.orchestrator/memory.db`. No external services are used.

### Architecture

```
MemoryManager (memory.py)
  |
  +-- MemoryStore (memory_store.py)     SQLite + FTS5 storage
  |     - memories table                content, summary, project, kind, embedding blob
  |     - profiles table                key/value user & project preferences
  |     - run_summaries table           per-run outcome + learnings
  |     - memories_fts (FTS5)           full-text keyword index
  |
  +-- Embeddings (embeddings.py)        sentence-transformers (optional)
        - all-MiniLM-L6-v2             384-dim float32 vectors, L2-normalised
        - cosine similarity ranking     dot product on normalised vectors
```

### Data flow

```
start_run()
  |
  +-> memory.build_context(instruction)
  |     1. Load user/project profiles
  |     2. Fetch recent run summaries
  |     3. Hybrid search (FTS5 keyword + vector cosine) for instruction
  |     4. Format as markdown context block
  |     5. Write to artifacts/memory_context.md
  |
  +-> (run executes...)
  |
  +-> build_worker_prompt(task)
  |     +-> memory.search(task.goal) -> inject relevant memories
  |
  +-> complete_run()
        +-> memory.add_run_summary(run_id, instruction, outcome, learnings)
```

### Search strategy

Hybrid search combines two approaches:

1. **Keyword** (SQLite FTS5) -- exact and stemmed token matching via `MATCH` queries
2. **Semantic** (vector cosine similarity) -- finds conceptually related memories even without keyword overlap

Results are merged and deduplicated. Memories found by both methods get `match_type: "hybrid"`.

### Graceful degradation

The embedding engine (`sentence-transformers`) is an optional dependency. When not installed:
- `MemoryManager` falls back to keyword-only search
- All storage, profiles, and run summaries work identically
- Install with `pip install -e ".[memory]"` to enable semantic search

### Memory kinds

| Kind | Source | Description |
|---|---|---|
| `observation` | auto | Facts observed during a run |
| `decision` | auto | Decisions made by the supervisor |
| `run_summary` | auto | Compressed outcome of a completed run |
| `preference` | manual | User-set preferences via `orch memory profile` |
| `manual` | manual | Free-form memories added via `orch memory add` |

### Storage location

```
.orchestrator/
  memory.db           # SQLite database (WAL mode)
  runs/
    <run_id>/
      artifacts/
        memory_context.md   # injected context for this run
```

---
## tmux conventions

- Session: `orch_<run_id>`
- Windows:
  - `supervisor`
  - `agent_01`, `agent_02`, ...
  - `watch` (optional)

Supervisor creates session/window(s) using `tmux new-session/new-window/send-keys`.

