#!/usr/bin/env python3
"""
Example: Using research task spawning and watchdog-based file monitoring

This example demonstrates:
1. How test failure escalation automatically spawns research tasks
2. How to use RunWatcher for event-driven monitoring
3. How to create log tailing windows in tmux
"""

from pathlib import Path
from orch.supervisor import Supervisor, ToolConfig
from orch.supervisor_with_watcher import SupervisorWithWatcher
from orch.runstore import RunStore
from orch.tmux import TmuxManager, TmuxConfig
from orch.config import AppConfig


def example_basic_research_spawning():
    """Example: Basic research task spawning on duplicate test failures"""

    # Setup
    repo_root = Path.cwd()
    config = AppConfig()
    store = RunStore(repo_root / config.orchestrator.state_dir)
    tmux = TmuxManager(TmuxConfig())

    tools = ToolConfig(
        codex_cli="codex",
        codex_worker_args=["--json", "--full-auto"],
        codex_research_args=["--json", "--search"],
        failure_duplicate_threshold=2,  # spawn research after 2 failures
    )

    supervisor = Supervisor(
        repo_root=repo_root,
        store=store,
        tmux=tmux,
        tools=tools,
    )

    # Start a run
    run_id = supervisor.start_run("Fix the authentication bug in login.py")

    # Simulate test failures (in practice, this would come from worker output)
    test_output_1 = """
    FAILED tests/test_auth.py::test_login - AssertionError: Login should return token
    File "src/auth.py", line 42
    """

    # First failure - recorded but no research
    sig1 = supervisor.record_test_failure(run_id, test_output_1)
    print(f"First failure: {sig1}")  # None - threshold not reached

    # Second failure with same signature - triggers research
    sig2 = supervisor.record_test_failure(run_id, test_output_1)
    print(f"Second failure: {sig2}")  # Returns signature - research spawned!

    # At this point, a research window has been created in tmux
    # The research agent is investigating the root cause
    print(f"Research task spawned for failure: {sig2}")


def example_watchdog_monitoring():
    """Example: Using watchdog-based file monitoring"""

    # Setup
    repo_root = Path.cwd()
    config = AppConfig()
    store = RunStore(repo_root / config.orchestrator.state_dir)
    tmux = TmuxManager(TmuxConfig())

    tools = ToolConfig(
        codex_cli="codex",
        codex_worker_args=["--json", "--full-auto"],
        codex_research_args=["--json", "--search"],
        failure_duplicate_threshold=2,
    )

    supervisor = Supervisor(
        repo_root=repo_root,
        store=store,
        tmux=tmux,
        tools=tools,
    )

    # Wrap supervisor with watcher
    with SupervisorWithWatcher(supervisor, store) as monitored_supervisor:
        # Start a run
        run_id = supervisor.start_run("Implement feature X")

        # Start watching for events
        monitored_supervisor.start_monitoring_run(run_id)

        # Now the watcher will automatically detect:
        # - New events in events.ndjson
        # - Log file updates
        # - Worker completion events
        # - Research escalations

        print(f"Started event-driven monitoring for run {run_id}")
        print("The watcher will handle events as they occur...")

        # In a real scenario, you would keep the process running
        # For demo purposes, we'll just show the setup
        # monitored_supervisor will auto-cleanup on exit


def example_log_tailing():
    """Example: Creating log tailing windows"""

    # Setup
    repo_root = Path.cwd()
    config = AppConfig()
    store = RunStore(repo_root / config.orchestrator.state_dir)
    tmux = TmuxManager(TmuxConfig())

    tools = ToolConfig(
        codex_cli="codex",
        codex_worker_args=["--json", "--full-auto"],
    )

    supervisor = Supervisor(
        repo_root=repo_root,
        store=store,
        tmux=tmux,
        tools=tools,
    )

    # Start a run
    run_id = supervisor.start_run("Debug the API endpoints")
    run_root = store.run_root(run_id)

    # Get session name
    reg = store.read_registry(run_id)
    session = reg.session_name

    # Create a watch window that tails all logs
    tmux.create_watch_window(session, "watch", str(run_root))
    print(f"Created 'watch' window in session {session}")
    print("Attach with: tmux attach -t " + session)

    # Or tail specific log files
    log_files = [
        str(run_root / "logs" / "agent_01.log"),
        str(run_root / "logs" / "agent_02.log"),
    ]
    tmux.create_tail_window(session, "tail_workers", log_files)
    print("Created 'tail_workers' window for specific agents")


def example_combined_workflow():
    """Example: Complete workflow with all features"""

    # Setup
    repo_root = Path.cwd()
    config = AppConfig()
    store = RunStore(repo_root / config.orchestrator.state_dir)
    tmux = TmuxManager(TmuxConfig())

    tools = ToolConfig(
        codex_cli="codex",
        codex_worker_args=["--json", "--full-auto"],
        codex_research_args=["--json", "--search"],
        failure_duplicate_threshold=2,
    )

    supervisor = Supervisor(
        repo_root=repo_root,
        store=store,
        tmux=tmux,
        tools=tools,
    )

    # Start run
    run_id = supervisor.start_run("Implement comprehensive test suite")
    run_root = store.run_root(run_id)
    reg = store.read_registry(run_id)

    # Create watch window for real-time monitoring
    tmux.create_watch_window(reg.session_name, "watch", str(run_root))

    # Set up event-driven monitoring
    with SupervisorWithWatcher(supervisor, store) as monitored_supervisor:
        monitored_supervisor.start_monitoring_run(run_id)

        # Monitor workers (polling-based, complements watcher)
        # The watcher handles events, monitor_workers handles status
        success = supervisor.monitor_workers(run_id, poll_interval=2.0)

        if success:
            print("All workers completed successfully")
        else:
            print("Some workers failed - check logs and research outputs")

    print(f"\nTo view the tmux session:")
    print(f"  tmux attach -t {reg.session_name}")
    print(f"\nWindows:")
    print(f"  - supervisor: main control")
    print(f"  - agent_XX: worker windows")
    print(f"  - watch: real-time log tailing")
    print(f"  - research_XX: research task windows (if any failures)")


if __name__ == "__main__":
    import sys

    examples = {
        "research": example_basic_research_spawning,
        "watcher": example_watchdog_monitoring,
        "logs": example_log_tailing,
        "combined": example_combined_workflow,
    }

    if len(sys.argv) > 1 and sys.argv[1] in examples:
        examples[sys.argv[1]]()
    else:
        print("Usage: python research_and_monitoring_example.py [example]")
        print("\nAvailable examples:")
        for name in examples.keys():
            print(f"  - {name}")
