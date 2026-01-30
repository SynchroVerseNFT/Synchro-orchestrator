"""Tests for state.py Pydantic models."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from orch.state import (
    AgentSession,
    Event,
    Plan,
    PlanTask,
    Registry,
    RunMeta,
)


class TestRunMeta:
    """Test RunMeta model."""

    def test_create_basic(self):
        """Test basic RunMeta creation."""
        meta = RunMeta(
            run_id="2024-01-15_120000_run-abc123",
            instruction="Add tests",
            repo_path="/path/to/repo",
            created_at=datetime.now(timezone.utc),
        )
        assert meta.run_id == "2024-01-15_120000_run-abc123"
        assert meta.instruction == "Add tests"
        assert meta.repo_path == "/path/to/repo"
        assert meta.slack_channel is None
        assert meta.slack_thread_ts is None

    def test_create_with_slack(self):
        """Test RunMeta with Slack fields."""
        meta = RunMeta(
            run_id="test-run",
            instruction="Fix bug",
            repo_path="/repo",
            created_at=datetime.now(timezone.utc),
            slack_channel="#dev",
            slack_thread_ts="1234567890.123456",
        )
        assert meta.slack_channel == "#dev"
        assert meta.slack_thread_ts == "1234567890.123456"

    def test_serialization_roundtrip(self):
        """Test JSON serialization roundtrip."""
        meta = RunMeta(
            run_id="test-run",
            instruction="Test instruction",
            repo_path="/path",
            created_at=datetime(2024, 1, 15, 12, 0, 0, tzinfo=timezone.utc),
        )
        json_str = meta.model_dump_json()
        restored = RunMeta.model_validate_json(json_str)
        assert restored.run_id == meta.run_id
        assert restored.instruction == meta.instruction
        assert restored.repo_path == meta.repo_path
        assert restored.created_at == meta.created_at

    def test_model_dump(self):
        """Test model_dump produces correct dict."""
        meta = RunMeta(
            run_id="test",
            instruction="Do something",
            repo_path="/repo",
            created_at=datetime(2024, 1, 15, 12, 0, 0, tzinfo=timezone.utc),
        )
        dumped = meta.model_dump()
        assert dumped["run_id"] == "test"
        assert dumped["instruction"] == "Do something"
        assert dumped["slack_channel"] is None


class TestPlanTask:
    """Test PlanTask model."""

    def test_create_minimal(self):
        """Test minimal PlanTask creation."""
        task = PlanTask(
            id="t1",
            title="Task 1",
            goal="Do something",
        )
        assert task.id == "t1"
        assert task.title == "Task 1"
        assert task.goal == "Do something"
        assert task.paths == []
        assert task.depends_on == []
        assert task.risk == "low"
        assert task.requires_approval is False
        assert task.worker == "codex"
        assert task.worker_args_override is None
        assert task.acceptance == []

    def test_create_full(self):
        """Test PlanTask with all fields."""
        task = PlanTask(
            id="t2",
            title="High risk task",
            goal="Modify critical files",
            paths=["src/core.py", "src/api.py"],
            depends_on=["t1"],
            risk="high",
            requires_approval=True,
            worker="supervisor",
            worker_args_override=["--verbose", "--debug"],
            acceptance=["All tests pass", "No regressions"],
        )
        assert task.id == "t2"
        assert task.paths == ["src/core.py", "src/api.py"]
        assert task.depends_on == ["t1"]
        assert task.risk == "high"
        assert task.requires_approval is True
        assert task.worker == "supervisor"
        assert task.worker_args_override == ["--verbose", "--debug"]
        assert len(task.acceptance) == 2

    def test_invalid_risk_level(self):
        """Test that invalid risk level raises validation error."""
        with pytest.raises(Exception):  # Pydantic validation error
            PlanTask(
                id="t1",
                title="Task",
                goal="Goal",
                risk="critical",  # Invalid, should be low/medium/high
            )

    def test_invalid_worker_type(self):
        """Test that invalid worker type raises validation error."""
        with pytest.raises(Exception):  # Pydantic validation error
            PlanTask(
                id="t1",
                title="Task",
                goal="Goal",
                worker="invalid_worker",  # Invalid, should be codex/supervisor
            )

    def test_serialization_roundtrip(self):
        """Test JSON serialization roundtrip."""
        task = PlanTask(
            id="t1",
            title="Test task",
            goal="Test goal",
            paths=["src/test.py"],
            depends_on=["t0"],
            risk="medium",
            acceptance=["Tests pass"],
        )
        json_str = task.model_dump_json()
        restored = PlanTask.model_validate_json(json_str)
        assert restored.id == task.id
        assert restored.paths == task.paths
        assert restored.risk == task.risk


class TestPlan:
    """Test Plan model."""

    def test_create_empty(self):
        """Test Plan with no tasks."""
        plan = Plan(
            run_id="test-run",
            created_at=datetime.now(timezone.utc),
            tasks=[],
        )
        assert plan.run_id == "test-run"
        assert len(plan.tasks) == 0

    def test_create_with_tasks(self):
        """Test Plan with multiple tasks."""
        tasks = [
            PlanTask(id="t1", title="Task 1", goal="Goal 1"),
            PlanTask(id="t2", title="Task 2", goal="Goal 2", depends_on=["t1"]),
        ]
        plan = Plan(
            run_id="test-run",
            created_at=datetime.now(timezone.utc),
            tasks=tasks,
        )
        assert len(plan.tasks) == 2
        assert plan.tasks[0].id == "t1"
        assert plan.tasks[1].depends_on == ["t1"]

    def test_serialization_roundtrip(self):
        """Test JSON serialization roundtrip."""
        plan = Plan(
            run_id="test-run",
            created_at=datetime(2024, 1, 15, 12, 0, 0, tzinfo=timezone.utc),
            tasks=[
                PlanTask(id="t1", title="Task 1", goal="Goal 1"),
            ],
        )
        json_str = plan.model_dump_json()
        restored = Plan.model_validate_json(json_str)
        assert restored.run_id == plan.run_id
        assert len(restored.tasks) == 1
        assert restored.tasks[0].id == "t1"


class TestAgentSession:
    """Test AgentSession model."""

    def test_create_basic(self):
        """Test basic AgentSession creation."""
        session = AgentSession(
            agent_id="agent_01",
            tmux_window="agent_01",
        )
        assert session.agent_id == "agent_01"
        assert session.tmux_window == "agent_01"
        assert session.task_id is None
        assert session.status == "idle"
        assert session.last_heartbeat is None

    def test_create_running(self):
        """Test AgentSession in running state."""
        now = datetime.now(timezone.utc)
        session = AgentSession(
            agent_id="agent_02",
            tmux_window="worker_02",
            task_id="t1",
            status="running",
            last_heartbeat=now,
        )
        assert session.task_id == "t1"
        assert session.status == "running"
        assert session.last_heartbeat == now

    def test_invalid_status(self):
        """Test that invalid status raises validation error."""
        with pytest.raises(Exception):  # Pydantic validation error
            AgentSession(
                agent_id="agent_01",
                tmux_window="agent_01",
                status="unknown",  # Invalid
            )

    def test_serialization_roundtrip(self):
        """Test JSON serialization roundtrip."""
        session = AgentSession(
            agent_id="agent_01",
            tmux_window="agent_01",
            task_id="t1",
            status="done",
        )
        json_str = session.model_dump_json()
        restored = AgentSession.model_validate_json(json_str)
        assert restored.agent_id == session.agent_id
        assert restored.status == session.status


class TestRegistry:
    """Test Registry model."""

    def test_create_empty(self):
        """Test Registry with no agents."""
        reg = Registry(
            run_id="test-run",
            session_name="orch_test-run",
        )
        assert reg.run_id == "test-run"
        assert reg.session_name == "orch_test-run"
        assert len(reg.agents) == 0

    def test_create_with_agents(self):
        """Test Registry with multiple agents."""
        agents = [
            AgentSession(agent_id="agent_01", tmux_window="agent_01"),
            AgentSession(agent_id="agent_02", tmux_window="agent_02", status="running"),
        ]
        reg = Registry(
            run_id="test-run",
            session_name="orch_test-run",
            agents=agents,
        )
        assert len(reg.agents) == 2
        assert reg.agents[0].agent_id == "agent_01"
        assert reg.agents[1].status == "running"

    def test_serialization_roundtrip(self):
        """Test JSON serialization roundtrip."""
        reg = Registry(
            run_id="test-run",
            session_name="orch_test-run",
            agents=[
                AgentSession(agent_id="agent_01", tmux_window="agent_01"),
            ],
        )
        json_str = reg.model_dump_json()
        restored = Registry.model_validate_json(json_str)
        assert restored.run_id == reg.run_id
        assert len(restored.agents) == 1
        assert restored.agents[0].agent_id == "agent_01"


class TestEvent:
    """Test Event model."""

    def test_create_basic(self):
        """Test basic Event creation."""
        event = Event(
            ts=datetime.now(timezone.utc),
            run_id="test-run",
            actor="supervisor",
            event="run_created",
        )
        assert event.run_id == "test-run"
        assert event.actor == "supervisor"
        assert event.event == "run_created"
        assert event.data == {}

    def test_create_with_data(self):
        """Test Event with data payload."""
        event = Event(
            ts=datetime.now(timezone.utc),
            run_id="test-run",
            actor="agent_01",
            event="task_started",
            data={"task_id": "t1", "title": "Test task"},
        )
        assert event.data["task_id"] == "t1"
        assert event.data["title"] == "Test task"

    def test_serialization_roundtrip(self):
        """Test JSON serialization roundtrip."""
        event = Event(
            ts=datetime(2024, 1, 15, 12, 0, 0, tzinfo=timezone.utc),
            run_id="test-run",
            actor="supervisor",
            event="plan_created",
            data={"tasks": 5},
        )
        json_str = event.model_dump_json()
        restored = Event.model_validate_json(json_str)
        assert restored.run_id == event.run_id
        assert restored.actor == event.actor
        assert restored.event == event.event
        assert restored.data["tasks"] == 5

    def test_model_dump_with_datetime(self):
        """Test that model_dump handles datetime correctly."""
        event = Event(
            ts=datetime(2024, 1, 15, 12, 0, 0, tzinfo=timezone.utc),
            run_id="test-run",
            actor="supervisor",
            event="test",
        )
        dumped = event.model_dump()
        assert "ts" in dumped
        assert isinstance(dumped["ts"], datetime)
