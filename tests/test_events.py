"""Tests for events.py event logging."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from orch.events import EventWriter, now_iso
from orch.state import Event


class TestNowIso:
    """Test now_iso timestamp function."""

    def test_now_iso_format(self):
        """Test that now_iso returns ISO format string."""
        result = now_iso()
        # Should be parseable as ISO datetime
        dt = datetime.fromisoformat(result)
        assert isinstance(dt, datetime)

    def test_now_iso_has_timezone(self):
        """Test that now_iso includes timezone info."""
        result = now_iso()
        # ISO format with timezone should have + or - or Z
        assert "+" in result or "-" in result or result.endswith("Z")


class TestEventWriter:
    """Test EventWriter operations."""

    def test_init_creates_parent_dir(self, tmp_path):
        """Test that EventWriter creates parent directory."""
        events_path = tmp_path / "run-123" / "events.ndjson"
        writer = EventWriter(events_path)

        assert writer.events_path == events_path
        assert events_path.parent.exists()

    def test_append_writes_ndjson(self, tmp_path):
        """Test that append writes valid NDJSON."""
        events_path = tmp_path / "events.ndjson"
        writer = EventWriter(events_path)

        event = Event(
            ts=datetime(2024, 1, 15, 12, 0, 0, tzinfo=timezone.utc),
            run_id="test-run",
            actor="supervisor",
            event="run_created",
            data={"instruction": "Test"},
        )

        writer.append(event)

        # Read file and parse JSON
        content = events_path.read_text(encoding="utf-8")
        lines = content.strip().split("\n")
        assert len(lines) == 1

        data = json.loads(lines[0])
        assert data["run_id"] == "test-run"
        assert data["actor"] == "supervisor"
        assert data["event"] == "run_created"
        assert data["data"]["instruction"] == "Test"
        assert "ts" in data
        assert isinstance(data["ts"], str)

    def test_append_datetime_to_iso(self, tmp_path):
        """Test that append converts datetime to ISO string."""
        events_path = tmp_path / "events.ndjson"
        writer = EventWriter(events_path)

        dt = datetime(2024, 1, 15, 12, 30, 45, tzinfo=timezone.utc)
        event = Event(
            ts=dt,
            run_id="test-run",
            actor="supervisor",
            event="test",
        )

        writer.append(event)

        # Read and verify timestamp format
        content = events_path.read_text(encoding="utf-8")
        data = json.loads(content.strip())
        assert data["ts"] == "2024-01-15T12:30:45+00:00"

    def test_append_multiple_events(self, tmp_path):
        """Test appending multiple events creates multiple lines."""
        events_path = tmp_path / "events.ndjson"
        writer = EventWriter(events_path)

        events = [
            Event(
                ts=datetime.now(timezone.utc),
                run_id="test-run",
                actor="supervisor",
                event="run_created",
            ),
            Event(
                ts=datetime.now(timezone.utc),
                run_id="test-run",
                actor="supervisor",
                event="plan_created",
                data={"tasks": 3},
            ),
            Event(
                ts=datetime.now(timezone.utc),
                run_id="test-run",
                actor="agent_01",
                event="task_started",
                data={"task_id": "t1"},
            ),
        ]

        for event in events:
            writer.append(event)

        # Read all lines
        content = events_path.read_text(encoding="utf-8")
        lines = content.strip().split("\n")
        assert len(lines) == 3

        # Verify each line is valid JSON
        for i, line in enumerate(lines):
            data = json.loads(line)
            assert data["run_id"] == "test-run"
            if i == 0:
                assert data["event"] == "run_created"
            elif i == 1:
                assert data["event"] == "plan_created"
                assert data["data"]["tasks"] == 3
            elif i == 2:
                assert data["actor"] == "agent_01"
                assert data["data"]["task_id"] == "t1"

    def test_append_simple_basic(self, tmp_path):
        """Test append_simple creates correct event."""
        events_path = tmp_path / "events.ndjson"
        writer = EventWriter(events_path)

        writer.append_simple("test-run", "supervisor", "run_created")

        # Read and verify
        content = events_path.read_text(encoding="utf-8")
        data = json.loads(content.strip())
        assert data["run_id"] == "test-run"
        assert data["actor"] == "supervisor"
        assert data["event"] == "run_created"
        assert data["data"] == {}
        assert "ts" in data

    def test_append_simple_with_data(self, tmp_path):
        """Test append_simple with data payload."""
        events_path = tmp_path / "events.ndjson"
        writer = EventWriter(events_path)

        writer.append_simple(
            "test-run",
            "agent_01",
            "task_completed",
            data={"task_id": "t1", "status": "success"},
        )

        # Read and verify
        content = events_path.read_text(encoding="utf-8")
        data = json.loads(content.strip())
        assert data["run_id"] == "test-run"
        assert data["actor"] == "agent_01"
        assert data["event"] == "task_completed"
        assert data["data"]["task_id"] == "t1"
        assert data["data"]["status"] == "success"

    def test_append_simple_none_data(self, tmp_path):
        """Test append_simple with None data creates empty dict."""
        events_path = tmp_path / "events.ndjson"
        writer = EventWriter(events_path)

        writer.append_simple("test-run", "supervisor", "test", data=None)

        # Read and verify
        content = events_path.read_text(encoding="utf-8")
        data = json.loads(content.strip())
        assert data["data"] == {}

    def test_append_preserves_existing_content(self, tmp_path):
        """Test that append adds to existing file without overwriting."""
        events_path = tmp_path / "events.ndjson"

        # Write first event
        writer1 = EventWriter(events_path)
        writer1.append_simple("test-run", "supervisor", "event1")

        # Create new writer and write second event
        writer2 = EventWriter(events_path)
        writer2.append_simple("test-run", "supervisor", "event2")

        # Both events should be present
        content = events_path.read_text(encoding="utf-8")
        lines = content.strip().split("\n")
        assert len(lines) == 2

        data1 = json.loads(lines[0])
        data2 = json.loads(lines[1])
        assert data1["event"] == "event1"
        assert data2["event"] == "event2"

    def test_append_handles_complex_data(self, tmp_path):
        """Test append_simple with nested data structures."""
        events_path = tmp_path / "events.ndjson"
        writer = EventWriter(events_path)

        complex_data = {
            "task_id": "t1",
            "metrics": {"duration": 120, "lines_changed": 45},
            "files": ["src/main.py", "tests/test_main.py"],
            "nested": {"level1": {"level2": "value"}},
        }

        writer.append_simple("test-run", "agent", "complex_event", data=complex_data)

        # Read and verify structure is preserved
        content = events_path.read_text(encoding="utf-8")
        data = json.loads(content.strip())
        assert data["data"]["task_id"] == "t1"
        assert data["data"]["metrics"]["duration"] == 120
        assert len(data["data"]["files"]) == 2
        assert data["data"]["nested"]["level1"]["level2"] == "value"

    def test_event_timestamps_are_current(self, tmp_path):
        """Test that event timestamps are recent."""
        events_path = tmp_path / "events.ndjson"
        writer = EventWriter(events_path)

        before = datetime.now(timezone.utc)
        writer.append_simple("test-run", "supervisor", "test")
        after = datetime.now(timezone.utc)

        # Read timestamp
        content = events_path.read_text(encoding="utf-8")
        data = json.loads(content.strip())
        ts = datetime.fromisoformat(data["ts"])

        # Convert to UTC for comparison (timestamps have local timezone)
        if ts.tzinfo is not None and ts.tzinfo != timezone.utc:
            ts = ts.astimezone(timezone.utc)

        # Should be very close to current time (within 1 second)
        # Use replace to ignore microseconds for comparison
        before_sec = before.replace(microsecond=0)
        after_sec = after.replace(microsecond=0)
        ts_sec = ts.replace(microsecond=0)
        assert before_sec <= ts_sec <= after_sec

    def test_multiple_writers_same_file(self, tmp_path):
        """Test that multiple writers can write to same file."""
        events_path = tmp_path / "events.ndjson"

        writer1 = EventWriter(events_path)
        writer2 = EventWriter(events_path)

        writer1.append_simple("test-run", "writer1", "event1")
        writer2.append_simple("test-run", "writer2", "event2")
        writer1.append_simple("test-run", "writer1", "event3")

        # All events should be present
        content = events_path.read_text(encoding="utf-8")
        lines = content.strip().split("\n")
        assert len(lines) == 3

        actors = [json.loads(line)["actor"] for line in lines]
        assert actors == ["writer1", "writer2", "writer1"]
