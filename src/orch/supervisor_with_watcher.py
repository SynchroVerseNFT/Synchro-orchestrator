from __future__ import annotations

"""
Example integration of RunWatcher with Supervisor for event-driven monitoring.

This module demonstrates how to use watchdog-based file monitoring as an alternative
or complement to polling-based supervision.
"""

from pathlib import Path
from typing import Dict, Any, Optional
import logging

from .watcher import RunWatcher
from .supervisor import Supervisor
from .runstore import RunStore


logger = logging.getLogger(__name__)


class SupervisorWithWatcher:
    """Supervisor enhanced with watchdog-based file monitoring.

    This provides event-driven monitoring instead of or in addition to polling.
    """

    def __init__(self, supervisor: Supervisor, store: RunStore):
        self.supervisor = supervisor
        self.store = store
        self.watchers: Dict[str, RunWatcher] = {}

    def start_monitoring_run(self, run_id: str) -> None:
        """Start watching a run directory for changes.

        Args:
            run_id: The run ID to monitor
        """
        if run_id in self.watchers:
            logger.warning(f"Already monitoring run {run_id}")
            return

        run_root = self.store.run_root(run_id)

        # Create callbacks
        def on_event(event: Dict[str, Any]) -> None:
            self._handle_event(run_id, event)

        def on_log_update(agent_id: str, log_path: Path) -> None:
            self._handle_log_update(run_id, agent_id, log_path)

        def on_worker_done(actor: str) -> None:
            self._handle_worker_done(run_id, actor)

        # Create and start watcher
        watcher = RunWatcher(
            run_root=run_root,
            on_event=on_event,
            on_log_update=on_log_update,
            on_worker_done=on_worker_done,
        )
        watcher.start()

        self.watchers[run_id] = watcher
        logger.info(f"Started monitoring run {run_id}")

    def stop_monitoring_run(self, run_id: str) -> None:
        """Stop watching a run directory.

        Args:
            run_id: The run ID to stop monitoring
        """
        watcher = self.watchers.pop(run_id, None)
        if watcher:
            watcher.stop()
            logger.info(f"Stopped monitoring run {run_id}")

    def stop_all_monitoring(self) -> None:
        """Stop all active watchers."""
        for run_id in list(self.watchers.keys()):
            self.stop_monitoring_run(run_id)

    def _handle_event(self, run_id: str, event: Dict[str, Any]) -> None:
        """Handle a new event detected in events.ndjson.

        Args:
            run_id: The run ID
            event: Event dictionary from events.ndjson
        """
        event_type = event.get("event")
        actor = event.get("actor")

        logger.debug(f"Run {run_id}: Event {event_type} from {actor}")

        # Handle specific event types
        if event_type == "test_failed":
            # Test failure detected - could trigger additional analysis
            signature = event.get("data", {}).get("signature")
            count = event.get("data", {}).get("count", 0)
            logger.info(f"Run {run_id}: Test failure detected (signature={signature}, count={count})")

        elif event_type == "research_escalation_triggered":
            # Research was triggered - could notify or log
            signature = event.get("data", {}).get("signature")
            logger.info(f"Run {run_id}: Research escalation triggered for {signature}")

        elif event_type == "worker_done":
            # Worker completed - could trigger next steps
            logger.info(f"Run {run_id}: Worker {actor} completed")

        elif event_type == "run_completed" or event_type == "run_failed":
            # Run finished - could stop monitoring
            logger.info(f"Run {run_id}: Run finished with event {event_type}")
            # Optionally stop monitoring after completion
            # self.stop_monitoring_run(run_id)

    def _handle_log_update(self, run_id: str, agent_id: str, log_path: Path) -> None:
        """Handle a log file update.

        Args:
            run_id: The run ID
            agent_id: Agent ID from log filename
            log_path: Path to the updated log file
        """
        # Could read new log content, parse for errors, etc.
        logger.debug(f"Run {run_id}: Log updated for {agent_id}")

        # Example: detect errors in new log content
        try:
            # Read last few lines of log
            with log_path.open("r", encoding="utf-8") as f:
                f.seek(0, 2)  # End of file
                size = f.tell()
                # Read last 1KB
                f.seek(max(0, size - 1024))
                recent = f.read()

            # Check for error patterns
            if "error" in recent.lower() or "failed" in recent.lower():
                logger.warning(f"Run {run_id}: Possible error detected in {agent_id} logs")
        except Exception as e:
            logger.debug(f"Error reading log {log_path}: {e}")

    def _handle_worker_done(self, run_id: str, actor: str) -> None:
        """Handle worker completion event.

        Args:
            run_id: The run ID
            actor: Actor name from the event
        """
        logger.info(f"Run {run_id}: Worker {actor} finished")

        # Could trigger follow-up actions like:
        # - Starting next dependent task
        # - Running verification
        # - Updating progress summaries

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.stop_all_monitoring()
