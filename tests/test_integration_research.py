"""
Integration tests for research task spawning functionality
"""
import pytest
from pathlib import Path
from unittest.mock import Mock, patch, MagicMock
from datetime import datetime, timezone

from orch.supervisor import Supervisor, ToolConfig
from orch.researcher import FailureSignature
from orch.runstore import RunStore
from orch.tmux import TmuxManager, TmuxConfig
from orch.state import Registry, AgentSession


@pytest.fixture
def mock_tmux():
    """Mock TmuxManager"""
    tmux = Mock(spec=TmuxManager)
    tmux.list_windows.return_value = []
    return tmux


@pytest.fixture
def temp_store(tmp_path):
    """Create a temporary RunStore"""
    store = RunStore(tmp_path / ".orchestrator")
    return store


@pytest.fixture
def supervisor_setup(tmp_path, temp_store, mock_tmux):
    """Setup supervisor with all dependencies"""
    tools = ToolConfig(
        codex_cli="codex",
        codex_worker_args=["--json", "--full-auto"],
        codex_research_args=["--json", "--search"],
        failure_duplicate_threshold=2,
    )

    supervisor = Supervisor(
        repo_root=tmp_path,
        store=temp_store,
        tmux=mock_tmux,
        tools=tools,
    )

    return supervisor, temp_store, mock_tmux


def test_toolconfig_has_research_threshold():
    """Test that ToolConfig includes research threshold"""
    tools = ToolConfig(
        failure_duplicate_threshold=3,
    )
    assert tools.failure_duplicate_threshold == 3


def test_toolconfig_default_threshold():
    """Test that ToolConfig has default threshold"""
    tools = ToolConfig()
    assert tools.failure_duplicate_threshold == 2


def test_spawn_research_task_method_exists(supervisor_setup):
    """Test that spawn_research_task method exists"""
    supervisor, _, _ = supervisor_setup
    assert hasattr(supervisor, "spawn_research_task")
    assert callable(supervisor.spawn_research_task)


def test_record_test_failure_uses_threshold(supervisor_setup):
    """Test that record_test_failure respects the threshold"""
    supervisor, store, _ = supervisor_setup

    # Create a run
    meta = store.create_run("test instruction")
    run_id = meta.run_id
    run_root = store.run_root(run_id)

    # Setup registry
    reg = Registry(run_id=run_id, session_name="test_session", agents=[])
    store.write_registry(reg)

    # First failure
    test_output = """
    FAILED tests/test_example.py::test_foo - AssertionError
    File "src/example.py", line 10
    """

    result1 = supervisor.record_test_failure(run_id, test_output)
    assert result1 is None  # Threshold not reached

    # Second failure (same signature)
    result2 = supervisor.record_test_failure(run_id, test_output)
    assert result2 is not None  # Threshold reached, returns signature


def test_spawn_research_task_creates_window(supervisor_setup):
    """Test that spawn_research_task creates a tmux window"""
    supervisor, store, mock_tmux = supervisor_setup

    # Create run and registry
    meta = store.create_run("test instruction")
    run_id = meta.run_id
    reg = Registry(run_id=run_id, session_name="test_session", agents=[])
    store.write_registry(reg)

    # Create a failure signature
    failure_sig = FailureSignature(
        name="test_example.py::test_foo",
        fingerprint="test_example.py::test_foo|example.py:10"
    )

    # Spawn research task
    supervisor.spawn_research_task(run_id, failure_sig, "research_test123")

    # Verify tmux window was created
    mock_tmux.new_window.assert_called_once()
    call_args = mock_tmux.new_window.call_args
    assert call_args[0][0] == "test_session"  # session name
    assert "research" in call_args[0][1]  # window name contains "research"


def test_spawn_research_task_sends_command(supervisor_setup):
    """Test that spawn_research_task sends the codex command"""
    supervisor, store, mock_tmux = supervisor_setup

    # Create run and registry
    meta = store.create_run("test instruction")
    run_id = meta.run_id
    reg = Registry(run_id=run_id, session_name="test_session", agents=[])
    store.write_registry(reg)

    # Create a failure signature
    failure_sig = FailureSignature(
        name="test_example.py::test_foo",
        fingerprint="test_example.py::test_foo|example.py:10"
    )

    # Spawn research task
    supervisor.spawn_research_task(run_id, failure_sig, "research_test123")

    # Verify command was sent
    mock_tmux.send.assert_called_once()
    call_args = mock_tmux.send.call_args
    command = call_args[0][2]

    assert "codex" in command
    assert "--json" in command
    assert "--search" in command


def test_spawn_research_task_updates_registry(supervisor_setup):
    """Test that spawn_research_task updates the registry"""
    supervisor, store, mock_tmux = supervisor_setup

    # Create run and registry
    meta = store.create_run("test instruction")
    run_id = meta.run_id
    reg = Registry(run_id=run_id, session_name="test_session", agents=[])
    store.write_registry(reg)

    # Create a failure signature
    failure_sig = FailureSignature(
        name="test_example.py::test_foo",
        fingerprint="test_example.py::test_foo|example.py:10"
    )

    # Spawn research task
    supervisor.spawn_research_task(run_id, failure_sig, "research_test123")

    # Read updated registry
    updated_reg = store.read_registry(run_id)

    # Verify research agent was added
    assert len(updated_reg.agents) == 1
    research_agent = updated_reg.agents[0]
    assert research_agent.agent_id == "research_test123"
    assert research_agent.status == "running"


def test_spawn_research_task_creates_prompt_file(supervisor_setup):
    """Test that spawn_research_task creates a prompt file"""
    supervisor, store, mock_tmux = supervisor_setup

    # Create run and registry
    meta = store.create_run("test instruction")
    run_id = meta.run_id
    run_root = store.run_root(run_id)
    reg = Registry(run_id=run_id, session_name="test_session", agents=[])
    store.write_registry(reg)

    # Create a failure signature
    failure_sig = FailureSignature(
        name="test_example.py::test_foo",
        fingerprint="test_example.py::test_foo|example.py:10"
    )

    # Spawn research task
    supervisor.spawn_research_task(run_id, failure_sig, "research_test123")

    # Verify prompt file was created
    prompt_file = run_root / "artifacts" / "research_test123_prompt.txt"
    assert prompt_file.exists()

    # Verify prompt content
    content = prompt_file.read_text(encoding="utf-8")
    assert "RESEARCH TASK" in content
    assert failure_sig.name in content
    assert failure_sig.fingerprint in content


def test_record_test_failure_spawns_research_automatically(supervisor_setup):
    """Test that duplicate failures automatically spawn research"""
    supervisor, store, mock_tmux = supervisor_setup

    # Create run and registry
    meta = store.create_run("test instruction")
    run_id = meta.run_id
    reg = Registry(run_id=run_id, session_name="test_session", agents=[])
    store.write_registry(reg)

    # Test output with recognizable failure
    test_output = """
    FAILED tests/test_example.py::test_foo - AssertionError
    File "src/example.py", line 10
    """

    # First failure
    supervisor.record_test_failure(run_id, test_output)

    # Verify no research window created yet
    assert mock_tmux.new_window.call_count == 0

    # Second failure (triggers research)
    supervisor.record_test_failure(run_id, test_output)

    # Verify research window was created
    assert mock_tmux.new_window.call_count == 1

    # Verify registry was updated with research agent
    updated_reg = store.read_registry(run_id)
    assert len(updated_reg.agents) == 1
    assert updated_reg.agents[0].agent_id.startswith("research_")
