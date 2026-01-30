from __future__ import annotations

import json
import subprocess
from pathlib import Path
from datetime import datetime, timezone
import click

from .state import PlanTask
from .events import EventWriter
from .progress import ProgressWriter


def _ts() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


@click.command()
@click.option("--run-id", required=True)
@click.option("--task-id", required=True)
@click.option("--task-file", required=True, type=click.Path(exists=True))
def main(run_id: str, task_id: str, task_file: str):
    """Runs a single Codex worker task.

    This wrapper:
    - loads a PlanTask spec
    - invokes Codex CLI (placeholder)
    - writes events + progress

    NOTE: This skeleton does NOT assume Codex is installed here; it will
    try to run `codex` on PATH.
    """
    task_path = Path(task_file)
    task = PlanTask.model_validate_json(task_path.read_text(encoding="utf-8"))

    # Locate run root (task spec is in run artifacts)
    run_root = task_path.parent.parent  # .../runs/<run_id>
    ev = EventWriter(run_root / "events.ndjson")
    pw = ProgressWriter(run_root / "progress")

    agent_id = None
    # infer agent id from log filename convention if possible, else use task id
    actor = f"worker:{task_id}"

    pw.write_agent(actor, "running", f"Executing task {task_id}: {task.title}")
    ev.append_simple(run_id, actor, "worker_started", {"task_id": task_id})

    # Build a prompt (minimal here). In a full implementation, supervisor will write prompt.txt.
    prompt = f"""Task: {task.title}

Goal:
{task.goal}

Paths:
{task.paths}

Acceptance:
{task.acceptance}

Output: JSON or bullet summary of changes and test results.
"""

    # Invoke codex
    cmd = ["codex", "--json", "--full-auto", "-p", prompt]
    try:
        cp = subprocess.run(cmd, text=True, capture_output=True)
    except FileNotFoundError:
        msg = "Codex CLI not found on PATH. Install Codex CLI or update config."
        pw.write_agent(actor, "failed", msg, last_cmd=" ".join(cmd))
        ev.append_simple(run_id, actor, "worker_failed", {"error": msg})
        print(json.dumps({"status": "fail", "error": msg}))
        return

    # Save raw output
    (run_root / "logs" / f"{task_id}.codex.stdout").write_text(cp.stdout, encoding="utf-8")
    (run_root / "logs" / f"{task_id}.codex.stderr").write_text(cp.stderr, encoding="utf-8")

    if cp.returncode != 0:
        pw.write_agent(actor, "failed", f"Codex returned non-zero exit code: {cp.returncode}", last_cmd=" ".join(cmd))
        ev.append_simple(run_id, actor, "worker_failed", {"returncode": cp.returncode})
        print(cp.stdout)
        return

    pw.write_agent(actor, "done", f"Task {task_id} completed. Review logs/artifacts.")
    ev.append_simple(run_id, actor, "worker_done", {"task_id": task_id})
    print(cp.stdout)


if __name__ == "__main__":
    main()
