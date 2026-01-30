from __future__ import annotations

from pathlib import Path
from datetime import datetime, timezone
import json
import yaml
from .state import RunMeta, Plan, Registry


def make_run_id() -> str:
    # YYYY-MM-DD_HHMMSS_<short>
    ts = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d_%H%M%S")
    # small randomness without importing secrets
    import os
    short = os.urandom(3).hex()
    return f"{ts}_run-{short}"


class RunStore:
    def __init__(self, repo_root: Path, state_dir: str = ".orchestrator"):
        self.repo_root = repo_root
        self.state_root = (repo_root / state_dir).resolve()
        self.runs_dir = self.state_root / "runs"
        self.runs_dir.mkdir(parents=True, exist_ok=True)

    def create_run(self, instruction: str, slack_channel: str | None = None) -> RunMeta:
        run_id = make_run_id()
        run_root = self.runs_dir / run_id
        run_root.mkdir(parents=True, exist_ok=False)
        (run_root / "progress").mkdir()
        (run_root / "logs").mkdir()
        (run_root / "artifacts").mkdir()

        meta = RunMeta(
            run_id=run_id,
            instruction=instruction,
            repo_path=str(self.repo_root),
            created_at=datetime.now(timezone.utc).astimezone(),
            slack_channel=slack_channel,
        )
        (run_root / "run.yaml").write_text(yaml.safe_dump(meta.model_dump(), sort_keys=False), encoding="utf-8")
        return meta

    def run_root(self, run_id: str) -> Path:
        return self.runs_dir / run_id

    def write_plan(self, plan: Plan) -> None:
        p = self.run_root(plan.run_id) / "plan.json"
        p.write_text(plan.model_dump_json(indent=2), encoding="utf-8")

    def read_plan(self, run_id: str) -> Plan:
        p = self.run_root(run_id) / "plan.json"
        return Plan.model_validate_json(p.read_text(encoding="utf-8"))

    def write_registry(self, reg: Registry) -> None:
        p = self.run_root(reg.run_id) / "registry.json"
        p.write_text(reg.model_dump_json(indent=2), encoding="utf-8")

    def read_registry(self, run_id: str) -> Registry:
        p = self.run_root(run_id) / "registry.json"
        return Registry.model_validate_json(p.read_text(encoding="utf-8"))

    def read_run_meta(self, run_id: str) -> RunMeta:
        p = self.run_root(run_id) / "run.yaml"
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
        return RunMeta.model_validate(data)
