from __future__ import annotations

import json
from pathlib import Path
from datetime import datetime, timezone
from .state import Event


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class EventWriter:
    def __init__(self, events_path: Path):
        self.events_path = events_path
        self.events_path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, event: Event) -> None:
        line = event.model_dump()
        # datetime -> iso
        line["ts"] = event.ts.isoformat(timespec="seconds")
        self.events_path.open("a", encoding="utf-8").write(json.dumps(line) + "\n")

    def append_simple(self, run_id: str, actor: str, event: str, data: dict | None = None) -> None:
        ev = Event(
            ts=datetime.now(timezone.utc).astimezone(),
            run_id=run_id,
            actor=actor,
            event=event,
            data=data or {},
        )
        self.append(ev)
