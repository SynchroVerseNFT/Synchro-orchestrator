"""Tests for supervisor.py orchestration logic."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, Mock, call, patch

import pytest

from orch.runstore import RunStore
from orch.state import AgentSession, Plan, PlanTask, Registry
from orch.supervisor import Supervisor, ToolConfig
from orch.tmux import TmuxConfig, TmuxManager


@pytest.fixture
def mock_tmux():
    """Create a mock TmuxManager."""
    tmux = Mock(spec=TmuxManager)
    tmux.ensure_session = Mock()
    tmux.new_window = Mock()
    tmux.send = Mock()
    tmux.list_windows = Mock(return_value=[])
    return tmux


@pytest.fixture
def supervisor(tmp_path, mock_tmux):
    """Create a Supervisor instance with mocked dependencies."""
    store = RunStore(tmp_path)
    tools = ToolConfig(
        claude_cli="claude",
        codex_cli="codex",
        codex_worker_args=["--json", "--full-auto"],
    )
    return Supervisor(
        repo_root=tmp_path,
        store=store,
        tmux=mock_tmux,
        tools=tools,
    )


class TestToolConfig:
    """Test ToolConfig dataclass."""

    def test_default_values(self):
        """Test ToolConfig default values."""
        cfg = ToolConfig()
        assert cfg.claude_cli == "claude"
        assert cfg.codex_cli == "codex"
        assert cfg.codex_worker_args is None
        assert cfg.codex_research_args is None

    def test_custom_values(self):
        """Test ToolConfig with custom values."""
        cfg = ToolConfig(
            claude_cli="/usr/local/bin/claude",
            codex_cli="codex-beta",
            codex_worker_args=["--verbose"],
            codex_research_args=["--deep"],
        )
        assert cfg.claude_cli == "/usr/local/bin/claude"
        assert cfg.codex_cli == "codex-beta"
        assert cfg.codex_worker_args == ["--verbose"]
        assert cfg.codex_research_args == ["--deep"]


class TestSupervisorInit:
    """Test Supervisor initialization."""

    def test_init(self, tmp_path, mock_tmux):
        """Test Supervisor initialization."""
        store = RunStore(tmp_path)
        tools = ToolConfig()
        supervisor = Supervisor(
            repo_root=tmp_path,
            store=store,
            tmux=mock_tmux,
            tools=tools,
        )

        assert supervisor.repo_root == tmp_path
        assert supervisor.store == store
        assert supervisor.tmux == mock_tmux
        assert supervisor.tools == tools
        assert supervisor.slack is None

    def test_init_with_slack(self, tmp_path, mock_tmux):
        """Test Supervisor initialization with Slack client."""
        store = RunStore(tmp_path)
        tools = ToolConfig()
        mock_slack = Mock()
        supervisor = Supervisor(
            repo_root=tmp_path,
            store=store,
            tmux=mock_tmux,
            tools=tools,
            slack_client=mock_slack,
        )

        assert supervisor.slack == mock_slack


class TestCreateSimplePlan:
    """Test create_simple_plan method."""

    def test_create_simple_plan(self, supervisor):
        """Test that create_simple_plan generates valid plan."""
        plan = supervisor.create_simple_plan("test-run", "Add tests to the project")

        assert plan.run_id == "test-run"
        assert plan.created_at is not None
        assert len(plan.tasks) == 2

        # Check first task
        task1 = plan.tasks[0]
        assert task1.id == "t1"
        assert "analysis" in task1.title.lower()
        assert "Add tests to the project" in task1.goal
        assert task1.worker == "codex"
        assert task1.risk == "low"

        # Check second task
        task2 = plan.tasks[1]
        assert task2.id == "t2"
        assert "implement" in task2.title.lower()
        assert task2.worker == "codex"
        assert task2.risk == "medium"


class TestStartRun:
    """Test start_run method."""

    def test_start_run_creates_meta(self, supervisor):
        """Test that start_run creates run metadata."""
        run_id = supervisor.start_run("Test instruction")

        assert run_id is not None
        run_root = supervisor.store.run_root(run_id)
        assert run_root.exists()
        assert (run_root / "run.yaml").exists()

    def test_start_run_creates_plan(self, supervisor):
        """Test that start_run creates and persists plan."""
        run_id = supervisor.start_run("Test instruction")

        plan = supervisor.store.read_plan(run_id)
        assert plan.run_id == run_id
        assert len(plan.tasks) >= 1

    def test_start_run_creates_tmux_session(self, supervisor, mock_tmux):
        """Test that start_run ensures tmux session exists."""
        run_id = supervisor.start_run("Test instruction")

        # Should call ensure_session with correct session name
        mock_tmux.ensure_session.assert_called_once()
        call_args = mock_tmux.ensure_session.call_args
        assert call_args[1]["session"] == f"orch_{run_id}"
        assert call_args[1]["window"] == "supervisor"

    def test_start_run_creates_registry(self, supervisor):
        """Test that start_run creates registry."""
        run_id = supervisor.start_run("Test instruction")

        registry = supervisor.store.read_registry(run_id)
        assert registry.run_id == run_id
        assert registry.session_name == f"orch_{run_id}"
        # Should have agents spawned
        assert len(registry.agents) > 0

    def test_start_run_spawns_workers(self, supervisor, mock_tmux):
        """Test that start_run spawns worker processes."""
        run_id = supervisor.start_run("Test instruction")

        # Should create windows for workers
        assert mock_tmux.new_window.call_count > 0
        # Should send commands to workers
        assert mock_tmux.send.call_count > 0

    def test_start_run_writes_progress(self, supervisor):
        """Test that start_run writes progress files."""
        run_id = supervisor.start_run("Test instruction")

        run_root = supervisor.store.run_root(run_id)
        progress_dir = run_root / "progress"
        supervisor_progress = progress_dir / "supervisor.md"

        assert supervisor_progress.exists()
        content = supervisor_progress.read_text(encoding="utf-8")
        assert "EXECUTE" in content or "Supervisor Progress" in content

    def test_start_run_writes_events(self, supervisor):
        """Test that start_run writes events."""
        run_id = supervisor.start_run("Test instruction")

        run_root = supervisor.store.run_root(run_id)
        events_file = run_root / "events.ndjson"

        assert events_file.exists()
        content = events_file.read_text(encoding="utf-8")
        assert "run_created" in content
        assert "plan_created" in content

    def test_start_run_with_slack(self, supervisor):
        """Test start_run with slack_channel."""
        run_id = supervisor.start_run("Test instruction", slack_channel="#dev")

        run_root = supervisor.store.run_root(run_id)
        # Verify slack channel is persisted (in run.yaml)
        import yaml

        run_yaml = yaml.safe_load((run_root / "run.yaml").read_text(encoding="utf-8"))
        assert run_yaml["slack_channel"] == "#dev"


class TestSpawnWorkers:
    """Test _spawn_workers method."""

    def test_spawn_workers_creates_windows(self, supervisor, mock_tmux):
        """Test that _spawn_workers creates tmux windows."""
        meta = supervisor.store.create_run("Test")
        plan = Plan(
            run_id=meta.run_id,
            created_at=datetime.now(timezone.utc),
            tasks=[
                PlanTask(id="t1", title="Task 1", goal="Goal 1"),
                PlanTask(id="t2", title="Task 2", goal="Goal 2"),
            ],
        )
        supervisor.store.write_plan(plan)

        reg = Registry(run_id=meta.run_id, session_name=f"orch_{meta.run_id}", agents=[])
        supervisor.store.write_registry(reg)

        supervisor._spawn_workers(meta.run_id, plan, max_agents=2)

        # Should create windows for both agents
        assert mock_tmux.new_window.call_count == 2
        calls = mock_tmux.new_window.call_args_list
        assert calls[0][0] == (f"orch_{meta.run_id}", "agent_01")
        assert calls[1][0] == (f"orch_{meta.run_id}", "agent_02")

    def test_spawn_workers_sends_commands(self, supervisor, mock_tmux):
        """Test that _spawn_workers sends commands to tmux windows."""
        meta = supervisor.store.create_run("Test")
        plan = Plan(
            run_id=meta.run_id,
            created_at=datetime.now(timezone.utc),
            tasks=[PlanTask(id="t1", title="Task 1", goal="Goal 1")],
        )
        supervisor.store.write_plan(plan)

        reg = Registry(run_id=meta.run_id, session_name=f"orch_{meta.run_id}", agents=[])
        supervisor.store.write_registry(reg)

        supervisor._spawn_workers(meta.run_id, plan, max_agents=1)

        # Should send command to worker
        assert mock_tmux.send.call_count == 1
        call_args = mock_tmux.send.call_args[0]
        command = call_args[2]
        assert "python -m orch.worker_runner" in command
        assert f"--run-id '{meta.run_id}'" in command
        assert "--task-id 't1'" in command

    def test_spawn_workers_updates_registry(self, supervisor, mock_tmux):
        """Test that _spawn_workers updates registry."""
        meta = supervisor.store.create_run("Test")
        plan = Plan(
            run_id=meta.run_id,
            created_at=datetime.now(timezone.utc),
            tasks=[
                PlanTask(id="t1", title="Task 1", goal="Goal 1"),
                PlanTask(id="t2", title="Task 2", goal="Goal 2"),
            ],
        )
        supervisor.store.write_plan(plan)

        reg = Registry(run_id=meta.run_id, session_name=f"orch_{meta.run_id}", agents=[])
        supervisor.store.write_registry(reg)

        supervisor._spawn_workers(meta.run_id, plan, max_agents=2)

        # Check updated registry
        updated_reg = supervisor.store.read_registry(meta.run_id)
        assert len(updated_reg.agents) == 2
        assert updated_reg.agents[0].agent_id == "agent_01"
        assert updated_reg.agents[0].task_id == "t1"
        assert updated_reg.agents[0].status == "running"

    def test_spawn_workers_respects_max_agents(self, supervisor, mock_tmux):
        """Test that _spawn_workers respects max_agents limit."""
        meta = supervisor.store.create_run("Test")
        plan = Plan(
            run_id=meta.run_id,
            created_at=datetime.now(timezone.utc),
            tasks=[
                PlanTask(id="t1", title="Task 1", goal="Goal 1"),
                PlanTask(id="t2", title="Task 2", goal="Goal 2"),
                PlanTask(id="t3", title="Task 3", goal="Goal 3"),
            ],
        )
        supervisor.store.write_plan(plan)

        reg = Registry(run_id=meta.run_id, session_name=f"orch_{meta.run_id}", agents=[])
        supervisor.store.write_registry(reg)

        supervisor._spawn_workers(meta.run_id, plan, max_agents=2)

        # Should only spawn 2 workers
        assert mock_tmux.new_window.call_count == 2
        updated_reg = supervisor.store.read_registry(meta.run_id)
        assert len(updated_reg.agents) == 2

    def test_spawn_workers_skips_existing_windows(self, supervisor, mock_tmux):
        """Test that _spawn_workers skips existing windows."""
        meta = supervisor.store.create_run("Test")
        plan = Plan(
            run_id=meta.run_id,
            created_at=datetime.now(timezone.utc),
            tasks=[PlanTask(id="t1", title="Task 1", goal="Goal 1")],
        )
        supervisor.store.write_plan(plan)

        reg = Registry(run_id=meta.run_id, session_name=f"orch_{meta.run_id}", agents=[])
        supervisor.store.write_registry(reg)

        # Mock that window already exists
        mock_tmux.list_windows.return_value = ["agent_01"]

        supervisor._spawn_workers(meta.run_id, plan, max_agents=1)

        # Should not create window if it exists
        mock_tmux.new_window.assert_not_called()
        # But should still send command
        assert mock_tmux.send.call_count == 1

    def test_spawn_workers_writes_task_specs(self, supervisor, mock_tmux):
        """Test that _spawn_workers writes task spec files."""
        meta = supervisor.store.create_run("Test")
        plan = Plan(
            run_id=meta.run_id,
            created_at=datetime.now(timezone.utc),
            tasks=[PlanTask(id="t1", title="Task 1", goal="Goal 1", risk="high")],
        )
        supervisor.store.write_plan(plan)

        reg = Registry(run_id=meta.run_id, session_name=f"orch_{meta.run_id}", agents=[])
        supervisor.store.write_registry(reg)

        supervisor._spawn_workers(meta.run_id, plan, max_agents=1)

        # Check task spec file was written
        task_spec = supervisor.store.run_root(meta.run_id) / "artifacts" / "t1.task.json"
        assert task_spec.exists()

        import json

        task_data = json.loads(task_spec.read_text(encoding="utf-8"))
        assert task_data["id"] == "t1"
        assert task_data["title"] == "Task 1"
        assert task_data["risk"] == "high"


class TestRecordTestFailure:
    """Test record_test_failure method."""

    @patch("orch.supervisor.extract_failure_signature")
    def test_record_test_failure_no_signature(self, mock_extract, supervisor):
        """Test record_test_failure when no signature found."""
        mock_extract.return_value = None

        run_id = supervisor.start_run("Test")
        result = supervisor.record_test_failure(run_id, "random output")

        assert result is None

    @patch("orch.supervisor.extract_failure_signature")
    def test_record_test_failure_first_occurrence(self, mock_extract, supervisor):
        """Test record_test_failure on first occurrence."""
        from orch.researcher import FailureSignature

        mock_extract.return_value = FailureSignature(
            name="test_login", fingerprint="test_login|file.py:42"
        )

        run_id = supervisor.start_run("Test")
        result = supervisor.record_test_failure(run_id, "FAILED test_login")

        # First occurrence should not trigger escalation
        assert result is None

        # Check signature was recorded
        hist_path = supervisor.store.run_root(run_id) / "artifacts" / "failure_signatures.txt"
        assert hist_path.exists()
        content = hist_path.read_text(encoding="utf-8")
        assert "test_login|file.py:42" in content

    @patch("orch.supervisor.Supervisor.spawn_research_task")
    @patch("orch.supervisor.extract_failure_signature")
    def test_record_test_failure_duplicate(self, mock_extract, mock_spawn, supervisor):
        """Test record_test_failure on duplicate failure."""
        from orch.researcher import FailureSignature

        sig = FailureSignature(name="test_login", fingerprint="test_login|file.py:42")
        mock_extract.return_value = sig

        run_id = supervisor.start_run("Test")

        # Record first failure
        supervisor.record_test_failure(run_id, "FAILED test_login")
        # Record duplicate
        result = supervisor.record_test_failure(run_id, "FAILED test_login")

        # Second occurrence should trigger escalation
        assert result == "test_login|file.py:42"

        # Check events were written
        events_file = supervisor.store.run_root(run_id) / "events.ndjson"
        content = events_file.read_text(encoding="utf-8")
        assert "research_escalation_triggered" in content

        # Should have called spawn_research_task
        assert mock_spawn.called


class TestBuildWorkerPrompt:
    """Test build_worker_prompt method."""

    def test_build_worker_prompt_basic(self, supervisor):
        """Test build_worker_prompt generates prompt."""
        task = PlanTask(
            id="t1",
            title="Add tests",
            goal="Add comprehensive tests",
            paths=["src/main.py"],
            acceptance=["Tests pass", "Coverage > 80%"],
        )

        prompt = supervisor.build_worker_prompt("test-run", task)

        assert "Add comprehensive tests" in prompt
        assert "src/main.py" in prompt
        assert "Tests pass" in prompt
        assert "Coverage > 80%" in prompt

    def test_build_worker_prompt_includes_skills(self, supervisor, tmp_path):
        """Test build_worker_prompt includes relevant skills."""
        # Create a skill file
        skills_dir = tmp_path / ".claude" / "skills" / "global"
        skills_dir.mkdir(parents=True)
        skill_file = skills_dir / "testing.md"
        skill_file.write_text("# Testing Skill\nAlways write tests.", encoding="utf-8")

        task = PlanTask(
            id="t1",
            title="Add tests",
            goal="Add tests",
            paths=["src/main.py"],
        )

        prompt = supervisor.build_worker_prompt("test-run", task)

        assert "testing.md" in prompt or "Testing Skill" in prompt

    def test_build_worker_prompt_structure(self, supervisor):
        """Test build_worker_prompt has required structure."""
        task = PlanTask(
            id="t1",
            title="Fix bug",
            goal="Fix authentication bug",
            paths=["src/auth.py"],
            acceptance=["Bug is fixed"],
        )

        prompt = supervisor.build_worker_prompt("test-run", task)

        # Check for required sections
        assert "GOAL:" in prompt
        assert "TARGET PATHS:" in prompt
        assert "CONSTRAINTS:" in prompt
        assert "ACCEPTANCE:" in prompt
        assert "OUTPUT FORMAT" in prompt
