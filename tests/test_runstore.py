"""Tests for runstore.py filesystem operations."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

from orch.runstore import RunStore, make_run_id
from orch.state import AgentSession, Plan, PlanTask, Registry


class TestMakeRunId:
    """Test run ID generation."""

    def test_make_run_id_format(self):
        """Test that run ID has expected format."""
        run_id = make_run_id()
        # Expected format: YYYY-MM-DD_HHMMSS_run-<hex>
        parts = run_id.split("_")
        assert len(parts) == 3
        assert parts[2].startswith("run-")
        # Should have 6 hex chars after "run-"
        hex_part = parts[2][4:]
        assert len(hex_part) == 6
        assert all(c in "0123456789abcdef" for c in hex_part)

    def test_make_run_id_unique(self):
        """Test that consecutive calls produce different IDs."""
        id1 = make_run_id()
        id2 = make_run_id()
        # At minimum, the random suffix should differ
        assert id1 != id2


class TestRunStore:
    """Test RunStore operations."""

    def test_init_creates_directories(self, tmp_path):
        """Test that RunStore.__init__ creates necessary directories."""
        store = RunStore(tmp_path)
        assert store.repo_root == tmp_path
        assert store.state_root == tmp_path / ".orchestrator"
        assert store.runs_dir == tmp_path / ".orchestrator" / "runs"
        assert store.runs_dir.exists()

    def test_init_custom_state_dir(self, tmp_path):
        """Test RunStore with custom state directory."""
        store = RunStore(tmp_path, state_dir="custom_state")
        assert store.state_root == tmp_path / "custom_state"
        assert store.runs_dir == tmp_path / "custom_state" / "runs"
        assert store.runs_dir.exists()

    def test_create_run_basic(self, tmp_path):
        """Test basic run creation."""
        store = RunStore(tmp_path)
        meta = store.create_run("Test instruction")

        assert meta.run_id is not None
        assert meta.instruction == "Test instruction"
        assert meta.repo_path == str(tmp_path)
        assert meta.slack_channel is None
        assert meta.created_at is not None

        # Check directory structure
        run_root = store.run_root(meta.run_id)
        assert run_root.exists()
        assert (run_root / "progress").exists()
        assert (run_root / "logs").exists()
        assert (run_root / "artifacts").exists()
        assert (run_root / "run.yaml").exists()

    def test_create_run_with_slack(self, tmp_path):
        """Test run creation with Slack channel."""
        store = RunStore(tmp_path)
        meta = store.create_run("Test instruction", slack_channel="#dev")

        assert meta.slack_channel == "#dev"

        # Verify it's persisted in YAML
        run_root = store.run_root(meta.run_id)
        yaml_content = yaml.safe_load((run_root / "run.yaml").read_text(encoding="utf-8"))
        assert yaml_content["slack_channel"] == "#dev"

    def test_create_run_writes_yaml(self, tmp_path):
        """Test that create_run writes valid YAML."""
        store = RunStore(tmp_path)
        meta = store.create_run("Test instruction")

        run_root = store.run_root(meta.run_id)
        yaml_path = run_root / "run.yaml"
        assert yaml_path.exists()

        # Load and validate YAML
        data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
        assert data["run_id"] == meta.run_id
        assert data["instruction"] == "Test instruction"
        assert data["repo_path"] == str(tmp_path)

    def test_create_run_fails_on_duplicate(self, tmp_path, monkeypatch):
        """Test that creating run with duplicate ID fails."""
        store = RunStore(tmp_path)

        # Create first run
        meta1 = store.create_run("First")

        # Monkeypatch make_run_id to return same ID
        def fixed_id():
            return meta1.run_id

        monkeypatch.setattr("orch.runstore.make_run_id", fixed_id)

        # Second run should fail
        with pytest.raises(FileExistsError):
            store.create_run("Second")

    def test_run_root(self, tmp_path):
        """Test run_root returns correct path."""
        store = RunStore(tmp_path)
        run_id = "test-run-123"
        expected = store.runs_dir / run_id
        assert store.run_root(run_id) == expected

    def test_write_and_read_plan(self, tmp_path):
        """Test plan persistence roundtrip."""
        store = RunStore(tmp_path)
        meta = store.create_run("Test")

        # Create a plan
        plan = Plan(
            run_id=meta.run_id,
            created_at=datetime.now(timezone.utc),
            tasks=[
                PlanTask(id="t1", title="Task 1", goal="Goal 1"),
                PlanTask(
                    id="t2",
                    title="Task 2",
                    goal="Goal 2",
                    depends_on=["t1"],
                    risk="high",
                    paths=["src/main.py"],
                ),
            ],
        )

        # Write plan
        store.write_plan(plan)

        # Verify file exists
        plan_path = store.run_root(meta.run_id) / "plan.json"
        assert plan_path.exists()

        # Read back
        restored = store.read_plan(meta.run_id)
        assert restored.run_id == plan.run_id
        assert len(restored.tasks) == 2
        assert restored.tasks[0].id == "t1"
        assert restored.tasks[1].depends_on == ["t1"]
        assert restored.tasks[1].risk == "high"

    def test_read_plan_file_not_found(self, tmp_path):
        """Test read_plan raises error if file doesn't exist."""
        store = RunStore(tmp_path)
        with pytest.raises(FileNotFoundError):
            store.read_plan("nonexistent-run")

    def test_write_plan_creates_valid_json(self, tmp_path):
        """Test that write_plan creates properly formatted JSON."""
        store = RunStore(tmp_path)
        meta = store.create_run("Test")

        plan = Plan(
            run_id=meta.run_id,
            created_at=datetime.now(timezone.utc),
            tasks=[PlanTask(id="t1", title="Task", goal="Goal")],
        )

        store.write_plan(plan)

        # Manually parse JSON
        plan_path = store.run_root(meta.run_id) / "plan.json"
        data = json.loads(plan_path.read_text(encoding="utf-8"))
        assert data["run_id"] == meta.run_id
        assert len(data["tasks"]) == 1
        assert data["tasks"][0]["id"] == "t1"

    def test_write_and_read_registry(self, tmp_path):
        """Test registry persistence roundtrip."""
        store = RunStore(tmp_path)
        meta = store.create_run("Test")

        # Create a registry
        reg = Registry(
            run_id=meta.run_id,
            session_name=f"orch_{meta.run_id}",
            agents=[
                AgentSession(agent_id="agent_01", tmux_window="agent_01"),
                AgentSession(
                    agent_id="agent_02",
                    tmux_window="agent_02",
                    task_id="t1",
                    status="running",
                ),
            ],
        )

        # Write registry
        store.write_registry(reg)

        # Verify file exists
        reg_path = store.run_root(meta.run_id) / "registry.json"
        assert reg_path.exists()

        # Read back
        restored = store.read_registry(meta.run_id)
        assert restored.run_id == reg.run_id
        assert restored.session_name == reg.session_name
        assert len(restored.agents) == 2
        assert restored.agents[0].agent_id == "agent_01"
        assert restored.agents[1].status == "running"

    def test_read_registry_file_not_found(self, tmp_path):
        """Test read_registry raises error if file doesn't exist."""
        store = RunStore(tmp_path)
        with pytest.raises(FileNotFoundError):
            store.read_registry("nonexistent-run")

    def test_write_registry_creates_valid_json(self, tmp_path):
        """Test that write_registry creates properly formatted JSON."""
        store = RunStore(tmp_path)
        meta = store.create_run("Test")

        reg = Registry(
            run_id=meta.run_id,
            session_name="test_session",
            agents=[],
        )

        store.write_registry(reg)

        # Manually parse JSON
        reg_path = store.run_root(meta.run_id) / "registry.json"
        data = json.loads(reg_path.read_text(encoding="utf-8"))
        assert data["run_id"] == meta.run_id
        assert data["session_name"] == "test_session"
        assert data["agents"] == []

    def test_multiple_runs_coexist(self, tmp_path):
        """Test that multiple runs can be created and accessed independently."""
        store = RunStore(tmp_path)

        meta1 = store.create_run("First instruction")
        meta2 = store.create_run("Second instruction")

        assert meta1.run_id != meta2.run_id

        # Both run directories should exist
        assert store.run_root(meta1.run_id).exists()
        assert store.run_root(meta2.run_id).exists()

        # Create different plans
        plan1 = Plan(
            run_id=meta1.run_id,
            created_at=datetime.now(timezone.utc),
            tasks=[PlanTask(id="t1", title="Task 1", goal="Goal 1")],
        )
        plan2 = Plan(
            run_id=meta2.run_id,
            created_at=datetime.now(timezone.utc),
            tasks=[PlanTask(id="t2", title="Task 2", goal="Goal 2")],
        )

        store.write_plan(plan1)
        store.write_plan(plan2)

        # Read back and verify isolation
        restored1 = store.read_plan(meta1.run_id)
        restored2 = store.read_plan(meta2.run_id)

        assert restored1.tasks[0].id == "t1"
        assert restored2.tasks[0].id == "t2"
