from __future__ import annotations

from pathlib import Path
from datetime import datetime, timezone


def _ts() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class ProgressWriter:
    def __init__(self, progress_dir: Path):
        self.progress_dir = progress_dir
        self.progress_dir.mkdir(parents=True, exist_ok=True)

    def write_supervisor(self, phase: str, summary: str, next_steps: list[str], blockers: list[str]) -> None:
        p = self.progress_dir / "supervisor.md"
        content = [
            f"# Supervisor Progress",
            f"- Updated: {_ts()}",
            f"- Phase: `{phase}`",
            "",
            "## Summary",
            summary.strip(),
            "",
            "## Next steps",
            *(f"- {s}" for s in next_steps),
            "",
            "## Blockers",
            *([f"- {b}" for b in blockers] if blockers else ["- None"]),
            "",
        ]
        p.write_text("\n".join(content), encoding="utf-8")

    def write_agent(self, agent_id: str, status: str, summary: str, last_cmd: str | None = None) -> None:
        p = self.progress_dir / f"{agent_id}.md"
        content = [
            f"# {agent_id} Progress",
            f"- Updated: {_ts()}",
            f"- Status: `{status}`",
            "",
            "## Summary",
            summary.strip(),
            "",
        ]
        if last_cmd:
            content += ["## Last command", f"`{last_cmd}`", ""]
        p.write_text("\n".join(content), encoding="utf-8")
