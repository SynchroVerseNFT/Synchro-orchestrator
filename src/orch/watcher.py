from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Callable, Optional, Dict, Any, Set
from threading import Thread, Event as ThreadEvent
from datetime import datetime

try:
    from watchdog.observers import Observer
    from watchdog.events import FileSystemEventHandler, FileSystemEvent
    WATCHDOG_AVAILABLE = True
except ImportError:
    WATCHDOG_AVAILABLE = False


class RunWatcher:
    """File watcher for orchestrator run directories using watchdog.

    Monitors:
    - events.ndjson for new events
    - log files for worker updates
    - artifacts directory for new outputs

    Callbacks are invoked on significant changes detected.
    """

    def __init__(
        self,
        run_root: Path,
        on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_log_update: Optional[Callable[[str, Path], None]] = None,
        on_worker_done: Optional[Callable[[str], None]] = None,
    ):
        """Initialize the run watcher.

        Args:
            run_root: Root directory of the run to watch
            on_event: Callback when new events are detected, receives event dict
            on_log_update: Callback when log files change, receives (agent_id, log_path)
            on_worker_done: Callback when worker_done event detected, receives agent_id
        """
        if not WATCHDOG_AVAILABLE:
            raise ImportError("watchdog library not installed. Run: pip install watchdog")

        self.run_root = run_root
        self.on_event = on_event
        self.on_log_update = on_log_update
        self.on_worker_done = on_worker_done

        self.observer: Optional[Observer] = None
        self._stop_event = ThreadEvent()
        self._event_thread: Optional[Thread] = None

        # Track last read position in events.ndjson
        self._events_file = run_root / "events.ndjson"
        self._last_event_pos = 0

        # Track known log files and their sizes
        self._log_sizes: Dict[Path, int] = {}

        # Track seen events to avoid duplicate callbacks
        self._seen_events: Set[str] = set()

    def start(self) -> None:
        """Start watching the run directory."""
        if self.observer is not None:
            raise RuntimeError("Watcher already started")

        # Initialize event file position
        if self._events_file.exists():
            self._last_event_pos = self._events_file.stat().st_size

        # Initialize log file sizes
        logs_dir = self.run_root / "logs"
        if logs_dir.exists():
            for log_file in logs_dir.glob("*.log"):
                self._log_sizes[log_file] = log_file.stat().st_size

        # Create observer and handler
        handler = _RunEventHandler(self)
        self.observer = Observer()

        # Watch the entire run directory
        self.observer.schedule(handler, str(self.run_root), recursive=True)
        self.observer.start()

        # Start event processing thread
        self._stop_event.clear()
        self._event_thread = Thread(target=self._process_events_loop, daemon=True)
        self._event_thread.start()

    def stop(self) -> None:
        """Stop watching the run directory."""
        if self.observer is None:
            return

        self._stop_event.set()
        if self._event_thread:
            self._event_thread.join(timeout=2.0)

        self.observer.stop()
        self.observer.join(timeout=2.0)
        self.observer = None

    def _process_events_loop(self) -> None:
        """Background thread that periodically checks for new events."""
        while not self._stop_event.is_set():
            try:
                self._check_new_events()
            except Exception as e:
                # Silently handle errors to avoid killing the thread
                pass
            time.sleep(0.5)  # Check every 500ms

    def _check_new_events(self) -> None:
        """Check for new events in events.ndjson."""
        if not self._events_file.exists():
            return

        current_size = self._events_file.stat().st_size
        if current_size <= self._last_event_pos:
            return

        # Read new events
        with self._events_file.open("r", encoding="utf-8") as f:
            f.seek(self._last_event_pos)
            new_lines = f.read()
            self._last_event_pos = f.tell()

        # Parse and process each new event
        for line in new_lines.strip().split("\n"):
            if not line.strip():
                continue

            try:
                event = json.loads(line)
                event_id = f"{event.get('ts')}:{event.get('actor')}:{event.get('event')}"

                # Avoid duplicate processing
                if event_id in self._seen_events:
                    continue
                self._seen_events.add(event_id)

                # General event callback
                if self.on_event:
                    self.on_event(event)

                # Special handling for worker_done
                if event.get("event") == "worker_done" and self.on_worker_done:
                    actor = event.get("actor", "")
                    self.on_worker_done(actor)

            except json.JSONDecodeError:
                # Skip malformed lines
                continue

    def _handle_log_update(self, log_path: Path) -> None:
        """Handle log file updates."""
        if not log_path.exists():
            return

        current_size = log_path.stat().st_size
        last_size = self._log_sizes.get(log_path, 0)

        if current_size > last_size:
            self._log_sizes[log_path] = current_size

            if self.on_log_update:
                # Extract agent_id from filename (e.g., agent_01.log -> agent_01)
                agent_id = log_path.stem
                self.on_log_update(agent_id, log_path)

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.stop()


class _RunEventHandler(FileSystemEventHandler):
    """Internal watchdog event handler."""

    def __init__(self, watcher: RunWatcher):
        self.watcher = watcher
        super().__init__()

    def on_modified(self, event: FileSystemEvent) -> None:
        if event.is_directory:
            return

        path = Path(event.src_path)

        # Handle events.ndjson - checked in background thread
        if path.name == "events.ndjson":
            # Processing happens in _process_events_loop
            pass

        # Handle log file updates
        elif path.suffix == ".log" and path.parent.name == "logs":
            self.watcher._handle_log_update(path)

    def on_created(self, event: FileSystemEvent) -> None:
        if event.is_directory:
            return

        path = Path(event.src_path)

        # Track new log files
        if path.suffix == ".log" and path.parent.name == "logs":
            self.watcher._log_sizes[path] = 0
            self.watcher._handle_log_update(path)
