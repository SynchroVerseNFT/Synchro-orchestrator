from __future__ import annotations

from pydantic import BaseModel, Field
from typing import List, Optional
from pathlib import Path
import os
import yaml


def _expand_env(v: str) -> str:
    # supports ${VAR} style in YAML values
    return os.path.expandvars(v)


class OrchestratorCfg(BaseModel):
    state_dir: str = ".orchestrator"
    max_agents: int = 4
    tmux_bin: str = "tmux"
    shell: str = "/bin/bash"
    minimize_human_in_loop: bool = True
    failure_duplicate_threshold: int = 2  # spawn research after N duplicate failures


class ClaudeCfg(BaseModel):
    cli: str = "claude"
    headless_args: List[str] = Field(default_factory=lambda: ["-p", "--output-format", "stream-json"])
    allowed_tools: List[str] = Field(default_factory=list)


class CodexCfg(BaseModel):
    cli: str = "codex"
    worker_args: List[str] = Field(default_factory=lambda: ["--json", "--full-auto"])
    research_args: List[str] = Field(default_factory=lambda: ["--json", "--search"])


class SlackCfg(BaseModel):
    enabled: bool = False
    app_token: Optional[str] = None
    bot_token: Optional[str] = None
    default_channel: str = "#dev"


class AppConfig(BaseModel):
    orchestrator: OrchestratorCfg = OrchestratorCfg()
    claude: ClaudeCfg = ClaudeCfg()
    codex: CodexCfg = CodexCfg()
    slack: SlackCfg = SlackCfg()

    @staticmethod
    def load(path: Path) -> "AppConfig":
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        # Expand env vars in string leaves
        def walk(x):
            if isinstance(x, dict):
                return {k: walk(v) for k, v in x.items()}
            if isinstance(x, list):
                return [walk(v) for v in x]
            if isinstance(x, str):
                return _expand_env(x)
            return x
        data = walk(data)
        return AppConfig.model_validate(data or {})
