# TASKS

This is an implementation checklist designed for parallel agent work.

## Agent A — Core orchestrator
- [x] Implement run creation + filesystem layout (`RunStore`)
- [x] Implement schemas: plan, registry, events (`state.py`)
- [x] Implement event writer (NDJSON) (`events.py`)
- [x] Implement progress writer (`progress.py`)
- [x] Implement supervisor state machine (`supervisor.py`)
- [x] Implement resume logic (`resume` command)

## Agent B — tmux manager
- [x] tmux session/window creation
- [x] sending commands to windows
- [x] checking window liveness
- [x] attach helper (`orch tmux attach`)
- [x] optional `watch` window that tails logs

## Agent C — Codex worker wrapper
- [x] `worker_runner.py`: read task spec → run codex CLI → capture output
- [x] emit events + progress updates
- [x] parse codex JSON output robustly

## Agent D — Slack bot
- [x] Socket Mode Slack bot using slack_bolt
- [x] Commands: start, status, approve, stop
- [x] Post periodic progress summaries (rate-limited)
- [x] Map Slack threads ↔ run_id

## Agent E — Self-evolution + skills loader
- [x] Load relevant skills by directory prefix
- [x] Write Claude skills under `.claude/skills/directories/<dir>/...`
- [x] Write Codex guidance under `.orchestrator/skills/directories/<dir>/...`
- [x] Create a summarizer that proposes skill updates from outcomes

## Agent F — Test failure escalation + research
- [x] Failure signature extraction
- [x] Duplicate detection logic
- [x] Research task generation (codex --search)
- [x] Inject research into fix tasks

## Integration
- [x] End-to-end demo: start run → spawn 2 agents → stream events → evolve skill files
- [x] Add minimal unit tests for signature extraction and state persistence
