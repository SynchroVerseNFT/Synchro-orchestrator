from __future__ import annotations

from pathlib import Path
from .config import AppConfig
from .tmux import TmuxConfig, TmuxManager
from .runstore import RunStore
from .supervisor import Supervisor, ToolConfig
from .memory import create_memory_manager


def _make_memory(repo_root, state_dir):
    db_path = (repo_root / state_dir / "memory.db").resolve()
    return create_memory_manager(db_path)


def start_run_from_instruction(instruction: str, config_path: str, slack_channel: str | None = None, slack_client=None) -> str:
    cfg = AppConfig.load(Path(config_path))
    repo_root = Path.cwd().resolve()
    store = RunStore(repo_root, state_dir=cfg.orchestrator.state_dir)
    tmux = TmuxManager(TmuxConfig(tmux_bin=cfg.orchestrator.tmux_bin, shell=cfg.orchestrator.shell))
    tools = ToolConfig(
        claude_cli=cfg.claude.cli,
        codex_cli=cfg.codex.cli,
        codex_worker_args=cfg.codex.worker_args,
        codex_research_args=cfg.codex.research_args,
    )
    memory = _make_memory(repo_root, cfg.orchestrator.state_dir)
    sup = Supervisor(repo_root=repo_root, store=store, tmux=tmux, tools=tools, slack_client=slack_client, memory=memory)
    return sup.start_run(instruction, slack_channel=slack_channel)
