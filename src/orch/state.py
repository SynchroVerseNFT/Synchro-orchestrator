from __future__ import annotations

from pydantic import BaseModel, Field
from typing import Any, Dict, List, Literal, Optional
from datetime import datetime


class RunMeta(BaseModel):
    run_id: str
    instruction: str
    repo_path: str
    created_at: datetime
    slack_channel: Optional[str] = None
    slack_thread_ts: Optional[str] = None


class PlanTask(BaseModel):
    id: str
    title: str
    goal: str
    paths: List[str] = Field(default_factory=list)
    depends_on: List[str] = Field(default_factory=list)
    risk: Literal["low", "medium", "high"] = "low"
    requires_approval: bool = False
    worker: Literal["codex", "supervisor"] = "codex"
    worker_args_override: Optional[List[str]] = None
    acceptance: List[str] = Field(default_factory=list)
    task_type: Literal["implement", "verify", "research"] = "implement"
    status: Literal["pending", "running", "done", "failed"] = "pending"
    result_summary: Optional[str] = None
    files_changed: List[str] = Field(default_factory=list)
    commands_run: List[str] = Field(default_factory=list)
    test_results: Optional[Dict[str, Any]] = None
    error_msg: Optional[str] = None


class Plan(BaseModel):
    run_id: str
    created_at: datetime
    tasks: List[PlanTask]


class AgentSession(BaseModel):
    agent_id: str
    tmux_window: str
    task_id: Optional[str] = None
    status: Literal["idle", "running", "done", "failed"] = "idle"
    last_heartbeat: Optional[datetime] = None


class Registry(BaseModel):
    run_id: str
    session_name: str
    agents: List[AgentSession] = Field(default_factory=list)


class Event(BaseModel):
    ts: datetime
    run_id: str
    actor: str
    event: str
    data: Dict[str, Any] = Field(default_factory=dict)
