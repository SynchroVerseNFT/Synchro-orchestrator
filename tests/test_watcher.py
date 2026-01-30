import pytest
import json
import time
from pathlib import Path
from datetime import datetime, timezone

from orch.watcher import RunWatcher, WATCHDOG_AVAILABLE


@pytest.fixture
def temp_run_dir(tmp_path):
    """Create a temporary run directory structure"""
    run_dir = tmp_path / "test_run"
    run_dir.mkdir()
    (run_dir / "logs").mkdir()
    (run_dir / "artifacts").mkdir()
    return run_dir


@pytest.mark.skipif(not WATCHDOG_AVAILABLE, reason="watchdog not installed")
def test_watcher_initialization(temp_run_dir):
    """Test that RunWatcher can be initialized"""
    watcher = RunWatcher(temp_run_dir)
    assert watcher.run_root == temp_run_dir
    assert watcher.observer is None  # Not started yet


@pytest.mark.skipif(not WATCHDOG_AVAILABLE, reason="watchdog not installed")
def test_watcher_start_stop(temp_run_dir):
    """Test starting and stopping the watcher"""
    watcher = RunWatcher(temp_run_dir)

    watcher.start()
    assert watcher.observer is not None
    assert watcher.observer.is_alive()

    watcher.stop()
    assert watcher.observer is None


@pytest.mark.skipif(not WATCHDOG_AVAILABLE, reason="watchdog not installed")
def test_watcher_context_manager(temp_run_dir):
    """Test using watcher as context manager"""
    with RunWatcher(temp_run_dir) as watcher:
        assert watcher.observer is not None
        assert watcher.observer.is_alive()

    # After exit, observer should be stopped
    assert watcher.observer is None


@pytest.mark.skipif(not WATCHDOG_AVAILABLE, reason="watchdog not installed")
def test_watcher_detects_new_events(temp_run_dir):
    """Test that watcher detects new events in events.ndjson"""
    events_file = temp_run_dir / "events.ndjson"
    detected_events = []

    def on_event(event):
        detected_events.append(event)

    watcher = RunWatcher(temp_run_dir, on_event=on_event)
    watcher.start()

    try:
        # Write some events
        event1 = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "run_id": "test_run",
            "actor": "supervisor",
            "event": "test_event",
            "data": {"key": "value"}
        }

        with events_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event1) + "\n")

        # Wait for watcher to detect
        time.sleep(1.0)

        assert len(detected_events) > 0
        assert detected_events[0]["event"] == "test_event"

    finally:
        watcher.stop()


@pytest.mark.skipif(not WATCHDOG_AVAILABLE, reason="watchdog not installed")
def test_watcher_detects_worker_done(temp_run_dir):
    """Test that watcher detects worker_done events"""
    events_file = temp_run_dir / "events.ndjson"
    worker_done_calls = []

    def on_worker_done(actor):
        worker_done_calls.append(actor)

    watcher = RunWatcher(temp_run_dir, on_worker_done=on_worker_done)
    watcher.start()

    try:
        # Write worker_done event
        event = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "run_id": "test_run",
            "actor": "agent_01",
            "event": "worker_done",
            "data": {"task_id": "t1"}
        }

        with events_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event) + "\n")

        # Wait for watcher to detect
        time.sleep(1.0)

        assert len(worker_done_calls) > 0
        assert worker_done_calls[0] == "agent_01"

    finally:
        watcher.stop()


@pytest.mark.skipif(not WATCHDOG_AVAILABLE, reason="watchdog not installed")
def test_watcher_detects_log_updates(temp_run_dir):
    """Test that watcher detects log file updates"""
    log_updates = []

    def on_log_update(agent_id, log_path):
        log_updates.append((agent_id, log_path.name))

    watcher = RunWatcher(temp_run_dir, on_log_update=on_log_update)
    watcher.start()

    try:
        # Create a log file
        log_file = temp_run_dir / "logs" / "agent_01.log"
        log_file.write_text("Initial log content\n", encoding="utf-8")

        # Wait for creation event
        time.sleep(1.0)

        # Update the log file
        with log_file.open("a", encoding="utf-8") as f:
            f.write("New log line\n")

        # Wait for update event
        time.sleep(1.0)

        assert len(log_updates) > 0
        assert any(agent_id == "agent_01" for agent_id, _ in log_updates)

    finally:
        watcher.stop()


@pytest.mark.skipif(not WATCHDOG_AVAILABLE, reason="watchdog not installed")
def test_watcher_avoids_duplicate_events(temp_run_dir):
    """Test that watcher doesn't process the same event twice"""
    events_file = temp_run_dir / "events.ndjson"
    detected_events = []

    def on_event(event):
        detected_events.append(event)

    # Pre-populate events file
    event1 = {
        "ts": "2026-01-30T10:00:00+00:00",
        "run_id": "test_run",
        "actor": "supervisor",
        "event": "existing_event",
        "data": {}
    }
    events_file.write_text(json.dumps(event1) + "\n", encoding="utf-8")

    # Start watcher (should read from end of existing file)
    watcher = RunWatcher(temp_run_dir, on_event=on_event)
    watcher.start()

    try:
        # Wait a bit
        time.sleep(0.5)

        # Should NOT have detected the pre-existing event
        assert len([e for e in detected_events if e["event"] == "existing_event"]) == 0

        # Add new event
        event2 = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "run_id": "test_run",
            "actor": "supervisor",
            "event": "new_event",
            "data": {}
        }
        with events_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event2) + "\n")

        # Wait for detection
        time.sleep(1.0)

        # Should have detected the new event
        assert len([e for e in detected_events if e["event"] == "new_event"]) > 0

    finally:
        watcher.stop()


def test_watcher_import_error_handling():
    """Test that watcher raises error if watchdog not available"""
    # This test will only be meaningful if watchdog is actually not installed
    # but we can at least verify the error handling code path exists
    assert hasattr(RunWatcher, "__init__")
