from __future__ import annotations

import subprocess
from dataclasses import dataclass
from typing import List, Optional


@dataclass
class TmuxConfig:
    tmux_bin: str = "tmux"
    shell: str = "/bin/bash"


class TmuxManager:
    def __init__(self, cfg: TmuxConfig):
        self.cfg = cfg

    def _run(self, args: List[str]) -> subprocess.CompletedProcess:
        return subprocess.run([self.cfg.tmux_bin, *args], text=True, capture_output=True)

    def ensure_session(self, session: str, window: str = "supervisor") -> None:
        # Create session if missing. If exists, no-op.
        # tmux has no direct "ensure" so we attempt and ignore failure if exists.
        cp = self._run(["has-session", "-t", session])
        if cp.returncode != 0:
            cp2 = self._run(["new-session", "-d", "-s", session, "-n", window, self.cfg.shell])
            if cp2.returncode != 0:
                raise RuntimeError(f"tmux new-session failed: {cp2.stderr.strip()}")

    def new_window(self, session: str, window: str) -> None:
        cp = self._run(["new-window", "-t", session, "-n", window, self.cfg.shell])
        if cp.returncode != 0:
            raise RuntimeError(f"tmux new-window failed: {cp.stderr.strip()}")

    def send(self, session: str, window: str, command: str) -> None:
        target = f"{session}:{window}"
        cp = self._run(["send-keys", "-t", target, command, "C-m"])
        if cp.returncode != 0:
            raise RuntimeError(f"tmux send-keys failed: {cp.stderr.strip()}")

    def list_windows(self, session: str) -> List[str]:
        cp = self._run(["list-windows", "-t", session, "-F", "#{window_name}"])
        if cp.returncode != 0:
            return []
        return [line.strip() for line in cp.stdout.splitlines() if line.strip()]

    def attach(self, session: str) -> None:
        # Attach is interactive; don't capture output
        subprocess.run([self.cfg.tmux_bin, "attach", "-t", session])

    def kill_session(self, session: str) -> None:
        self._run(["kill-session", "-t", session])

    def create_tail_window(self, session: str, window: str, log_files: List[str]) -> None:
        """Create a tmux window that tails one or more log files.

        Args:
            session: tmux session name
            window: window name to create
            log_files: list of log file paths to tail
        """
        if window not in self.list_windows(session):
            self.new_window(session, window)

        if not log_files:
            self.send(session, window, "echo 'No log files to tail'")
            return

        if len(log_files) == 1:
            # Single file: simple tail
            cmd = f"tail -f '{log_files[0]}'"
        else:
            # Multiple files: use tail with multiple files or multitail if available
            files_str = " ".join(f"'{f}'" for f in log_files)
            cmd = f"tail -f {files_str}"

        self.send(session, window, cmd)

    def create_watch_window(self, session: str, window: str, run_root: str) -> None:
        """Create a watch window that shows real-time output from all active workers.

        Args:
            session: tmux session name
            window: window name to create
            run_root: path to run root directory
        """
        if window not in self.list_windows(session):
            self.new_window(session, window)

        # Use tail -f on all log files in the logs directory
        cmd = f"tail -f '{run_root}/logs/'*.log 2>/dev/null || echo 'No logs yet. Waiting...'"
        self.send(session, window, cmd)
