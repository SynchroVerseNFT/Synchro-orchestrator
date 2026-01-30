# AGENTS

This repo is designed for a **Supervisor + Worker** pattern.

## Supervisor (Claude Code)
Role: Orchestrator / planner / decision-maker.
- Produces plans and assigns tasks to Codex workers.
- Merges results and drives run forward.
- Writes progress files and updates Slack.
- Maintains minimal human-in-loop gating.

Suggested invocation (example):
```bash
claude -p --output-format stream-json "Create plan.json for <instruction> using schemas in src/orch/state.py"
```

## Workers (Codex CLI)
Role: Execute scoped tasks.
- Each worker runs in its own tmux window.
- Each worker consumes a task spec JSON and outputs machine-readable status.

Suggested worker flags:
- Normal work: `--json --full-auto`
- Research escalation: `--json --search`

---

## Parallel agent split (recommended)
- Agent A: run store + supervisor core
- Agent B: tmux manager
- Agent C: worker wrapper (Codex runner)
- Agent D: Slack bot
- Agent E: skills/evolution loop
- Agent F: failure escalation / research

Each agent writes notes into the run's `progress/agent_XX.md` files.

