# Global Skill: Orchestrator behavior

- Prefer file-based state. Never rely solely on in-memory state.
- After every meaningful step, update:
  - `.orchestrator/runs/<run_id>/events.ndjson`
  - `.orchestrator/runs/<run_id>/progress/supervisor.md`
- Minimize human-in-loop; only ask for approvals on high-risk actions.
- When creating worker tasks, use strict input/output contracts.
