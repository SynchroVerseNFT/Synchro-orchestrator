# orchestrator-tmux-swarm

A **local desktop orchestrator** that runs in a user's terminal and uses **tmux** to spawn/track multiple **Codex CLI** worker agents, while a **Claude Code** "Supervisor" process orchestrates the run and posts progress to Slack.

This repository is a **runnable skeleton**:
- robust file-based run state (`.orchestrator/runs/<run_id>/...`)
- tmux session/window management
- Slack command ingestion + progress updates (Socket Mode)
- progress/events logging (NDJSON)
- "self-evolution" loop that writes directory-specific skills for Claude + repo guidance for Codex
- test-failure escalation that triggers a research step after repeated failures

> This does not bundle Claude Code or Codex; it **wraps their CLIs**.

---

## Quickstart

### 1) Prereqs
- Python 3.11+
- `tmux`
- Codex CLI installed and working in your shell
- Claude Code installed and working in your shell
- (Optional) Slack bot credentials (Socket Mode)

### 2) Install
```bash
python -m venv .venv
source .venv/bin/activate
pip install -U pip
pip install -e .
```

### 3) Configure
Copy the example config and edit it:

```bash
cp config.example.yaml config.yaml
```

### 4) Run from CLI
Start a run (creates a tmux session with supervisor + worker windows):

```bash
orch start "Fix failing tests in Plugins/SynchroLLM" --repo /path/to/repo --channel "#dev"
```

Attach to tmux:

```bash
orch tmux attach --run-id <run_id>
```

Resume a run:

```bash
orch resume --run-id <run_id>
```

### 5) Run Slack bot (optional)
```bash
orch slack run --config config.yaml
```

Then in Slack:

- `@Orchestrator do: <instruction>`
- or `/orchestrate <instruction>` (if you register a slash command)

---

## Concepts

### tmux layout
- Session: `orch_<run_id>`
- Windows:
  - `supervisor` (Claude Code headless orchestration)
  - `agent_01`, `agent_02`, ... (Codex workers)
  - `watch` (optional log tails)

### Run state on disk
All coordination is file-based so runs are restartable and auditable.

```
.orchestrator/runs/<run_id>/
  plan.json
  registry.json
  events.ndjson
  approvals.md
  progress/
    supervisor.md
    agent_01.md
  logs/
    supervisor.log
    agent_01.log
  artifacts/
    research.md
```

### Self-evolution / skills
- Claude Code: `.claude/skills/**/SKILL.md` (nested directory-specific skills)
- Codex: repo guidance in `.orchestrator/skills/**` which the supervisor injects into worker prompts
---

## Local Memory System

The orchestrator includes a **fully local** persistent memory layer -- inspired by [claude-supermemory](https://github.com/supermemoryai/claude-supermemory) but with zero external dependencies. All data stays on disk at `.orchestrator/memory.db`.

### What it does
- **Cross-run memory** -- the supervisor remembers past decisions, failure patterns, and learnings across runs
- **Hybrid search** -- keyword (SQLite FTS5) + semantic (sentence-transformers embeddings) search over all stored memories
- **Context injection** -- on run start, relevant past context is automatically loaded and written to `artifacts/memory_context.md`
- **Run capture** -- on run completion, outcomes and learnings are stored for future reference
- **Worker enrichment** -- worker prompts are automatically enriched with relevant past context
- **User/project profiles** -- store static preferences and dynamic project-specific context

### Install

Core memory (keyword search only -- no extra deps):
```bash
pip install -e .
```

Full memory with semantic search (downloads ~80MB model on first use, runs on CPU):
```bash
pip install -e ".[memory]"
```

### CLI commands

```bash
# Add a memory manually
orch memory add "Always run pytest -v before committing"

# Search memories (hybrid keyword + semantic)
orch memory search "auth refactor"

# Show recent memories
orch memory recent --limit 5 --kind decision

# Preview what context would be injected for an instruction
orch memory context "Fix failing tests in auth module"

# Set/get user or project preferences
orch memory profile preferred_test_runner "pytest -v"
orch memory profile preferred_test_runner

# Show stats
orch memory stats
```

### How it integrates

| Orchestrator phase | Memory action |
|---|---|
| `start_run` | Queries memory for relevant past context, writes `artifacts/memory_context.md` |
| `build_worker_prompt` | Injects relevant past memories into each worker's prompt |
| `complete_run` | Captures run outcome + learnings into memory |

### Data location

All memory data is stored locally at `.orchestrator/memory.db` (SQLite). Nothing leaves the machine. The embedding model is cached at `~/.cache/huggingface/` after first download.

---

## Security notes
- Do **not** store secrets in repo files. Use environment variables for Slack and any API keys.
- The orchestrator never prints secrets; logs are written under `.orchestrator/runs/`.

---

## Docs
- See `IMPLEMENTATION.md` for architecture + state machine.
- See `TASKS.md` for a split-by-agent implementation plan.
- See `AGENTS.md` for suggested agent roles.

