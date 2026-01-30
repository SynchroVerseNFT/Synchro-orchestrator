"""Tests for config.py configuration loading."""
from __future__ import annotations

import os
from pathlib import Path

import pytest
import yaml

from orch.config import (
    AppConfig,
    ClaudeCfg,
    CodexCfg,
    OrchestratorCfg,
    SlackCfg,
    _expand_env,
)


class TestExpandEnv:
    """Test _expand_env function."""

    def test_expand_env_no_vars(self):
        """Test _expand_env with no environment variables."""
        result = _expand_env("plain text")
        assert result == "plain text"

    def test_expand_env_with_var(self, monkeypatch):
        """Test _expand_env with environment variable."""
        monkeypatch.setenv("TEST_VAR", "test_value")
        result = _expand_env("prefix_${TEST_VAR}_suffix")
        assert result == "prefix_test_value_suffix"

    def test_expand_env_multiple_vars(self, monkeypatch):
        """Test _expand_env with multiple environment variables."""
        monkeypatch.setenv("VAR1", "value1")
        monkeypatch.setenv("VAR2", "value2")
        result = _expand_env("${VAR1}_and_${VAR2}")
        assert result == "value1_and_value2"

    def test_expand_env_undefined_var(self):
        """Test _expand_env with undefined variable (leaves it as-is)."""
        # Make sure var doesn't exist
        var_name = "NONEXISTENT_TEST_VAR_12345"
        if var_name in os.environ:
            del os.environ[var_name]
        result = _expand_env(f"${{{var_name}}}")
        # os.path.expandvars leaves undefined vars as-is
        assert var_name in result


class TestOrchestratorCfg:
    """Test OrchestratorCfg model."""

    def test_default_values(self):
        """Test OrchestratorCfg default values."""
        cfg = OrchestratorCfg()
        assert cfg.state_dir == ".orchestrator"
        assert cfg.max_agents == 4
        assert cfg.tmux_bin == "tmux"
        assert cfg.shell == "/bin/bash"
        assert cfg.minimize_human_in_loop is True

    def test_custom_values(self):
        """Test OrchestratorCfg with custom values."""
        cfg = OrchestratorCfg(
            state_dir="custom_state",
            max_agents=8,
            tmux_bin="/usr/local/bin/tmux",
            shell="/bin/zsh",
            minimize_human_in_loop=False,
        )
        assert cfg.state_dir == "custom_state"
        assert cfg.max_agents == 8
        assert cfg.tmux_bin == "/usr/local/bin/tmux"
        assert cfg.shell == "/bin/zsh"
        assert cfg.minimize_human_in_loop is False


class TestClaudeCfg:
    """Test ClaudeCfg model."""

    def test_default_values(self):
        """Test ClaudeCfg default values."""
        cfg = ClaudeCfg()
        assert cfg.cli == "claude"
        assert cfg.headless_args == ["-p", "--output-format", "stream-json"]
        assert cfg.allowed_tools == []

    def test_custom_values(self):
        """Test ClaudeCfg with custom values."""
        cfg = ClaudeCfg(
            cli="/usr/local/bin/claude",
            headless_args=["--verbose"],
            allowed_tools=["read", "write", "bash"],
        )
        assert cfg.cli == "/usr/local/bin/claude"
        assert cfg.headless_args == ["--verbose"]
        assert cfg.allowed_tools == ["read", "write", "bash"]


class TestCodexCfg:
    """Test CodexCfg model."""

    def test_default_values(self):
        """Test CodexCfg default values."""
        cfg = CodexCfg()
        assert cfg.cli == "codex"
        assert cfg.worker_args == ["--json", "--full-auto"]
        assert cfg.research_args == ["--json", "--search"]

    def test_custom_values(self):
        """Test CodexCfg with custom values."""
        cfg = CodexCfg(
            cli="codex-beta",
            worker_args=["--verbose", "--debug"],
            research_args=["--deep-search"],
        )
        assert cfg.cli == "codex-beta"
        assert cfg.worker_args == ["--verbose", "--debug"]
        assert cfg.research_args == ["--deep-search"]


class TestSlackCfg:
    """Test SlackCfg model."""

    def test_default_values(self):
        """Test SlackCfg default values."""
        cfg = SlackCfg()
        assert cfg.enabled is False
        assert cfg.app_token is None
        assert cfg.bot_token is None
        assert cfg.default_channel == "#dev"

    def test_custom_values(self):
        """Test SlackCfg with custom values."""
        cfg = SlackCfg(
            enabled=True,
            app_token="xapp-token",
            bot_token="xoxb-token",
            default_channel="#alerts",
        )
        assert cfg.enabled is True
        assert cfg.app_token == "xapp-token"
        assert cfg.bot_token == "xoxb-token"
        assert cfg.default_channel == "#alerts"


class TestAppConfig:
    """Test AppConfig model."""

    def test_default_values(self):
        """Test AppConfig with default values."""
        cfg = AppConfig()
        assert isinstance(cfg.orchestrator, OrchestratorCfg)
        assert isinstance(cfg.claude, ClaudeCfg)
        assert isinstance(cfg.codex, CodexCfg)
        assert isinstance(cfg.slack, SlackCfg)

    def test_custom_sections(self):
        """Test AppConfig with custom section values."""
        cfg = AppConfig(
            orchestrator=OrchestratorCfg(max_agents=10),
            claude=ClaudeCfg(cli="custom-claude"),
            codex=CodexCfg(cli="custom-codex"),
            slack=SlackCfg(enabled=True),
        )
        assert cfg.orchestrator.max_agents == 10
        assert cfg.claude.cli == "custom-claude"
        assert cfg.codex.cli == "custom-codex"
        assert cfg.slack.enabled is True

    def test_load_empty_config(self, tmp_path):
        """Test loading empty YAML config (uses all defaults)."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text("", encoding="utf-8")

        cfg = AppConfig.load(config_file)
        assert cfg.orchestrator.max_agents == 4
        assert cfg.claude.cli == "claude"
        assert cfg.slack.enabled is False

    def test_load_partial_config(self, tmp_path):
        """Test loading partial config (some defaults, some custom)."""
        config_file = tmp_path / "config.yaml"
        config_data = {
            "orchestrator": {"max_agents": 8},
            "claude": {"cli": "custom-claude"},
        }
        config_file.write_text(yaml.safe_dump(config_data), encoding="utf-8")

        cfg = AppConfig.load(config_file)
        assert cfg.orchestrator.max_agents == 8
        assert cfg.orchestrator.tmux_bin == "tmux"  # default
        assert cfg.claude.cli == "custom-claude"
        assert cfg.codex.cli == "codex"  # default

    def test_load_full_config(self, tmp_path):
        """Test loading full config with all sections."""
        config_file = tmp_path / "config.yaml"
        config_data = {
            "orchestrator": {
                "state_dir": "custom_state",
                "max_agents": 6,
                "tmux_bin": "/custom/tmux",
                "shell": "/bin/zsh",
                "minimize_human_in_loop": False,
            },
            "claude": {
                "cli": "claude-custom",
                "headless_args": ["--custom"],
                "allowed_tools": ["read", "write"],
            },
            "codex": {
                "cli": "codex-custom",
                "worker_args": ["--worker"],
                "research_args": ["--research"],
            },
            "slack": {
                "enabled": True,
                "app_token": "xapp-test",
                "bot_token": "xoxb-test",
                "default_channel": "#custom",
            },
        }
        config_file.write_text(yaml.safe_dump(config_data), encoding="utf-8")

        cfg = AppConfig.load(config_file)
        assert cfg.orchestrator.state_dir == "custom_state"
        assert cfg.orchestrator.max_agents == 6
        assert cfg.claude.cli == "claude-custom"
        assert cfg.claude.allowed_tools == ["read", "write"]
        assert cfg.codex.worker_args == ["--worker"]
        assert cfg.slack.enabled is True
        assert cfg.slack.app_token == "xapp-test"

    def test_load_with_env_vars(self, tmp_path, monkeypatch):
        """Test loading config with environment variable expansion."""
        monkeypatch.setenv("SLACK_APP_TOKEN", "xapp-from-env")
        monkeypatch.setenv("SLACK_BOT_TOKEN", "xoxb-from-env")
        monkeypatch.setenv("CUSTOM_STATE_DIR", "state_from_env")

        config_file = tmp_path / "config.yaml"
        config_data = {
            "orchestrator": {"state_dir": "${CUSTOM_STATE_DIR}"},
            "slack": {
                "enabled": True,
                "app_token": "${SLACK_APP_TOKEN}",
                "bot_token": "${SLACK_BOT_TOKEN}",
            },
        }
        config_file.write_text(yaml.safe_dump(config_data), encoding="utf-8")

        cfg = AppConfig.load(config_file)
        assert cfg.orchestrator.state_dir == "state_from_env"
        assert cfg.slack.app_token == "xapp-from-env"
        assert cfg.slack.bot_token == "xoxb-from-env"

    def test_load_nested_env_vars(self, tmp_path, monkeypatch):
        """Test env var expansion in nested structures."""
        monkeypatch.setenv("TOOL_1", "read")
        monkeypatch.setenv("TOOL_2", "write")

        config_file = tmp_path / "config.yaml"
        config_data = {
            "claude": {
                "allowed_tools": ["${TOOL_1}", "${TOOL_2}", "bash"],
            },
        }
        config_file.write_text(yaml.safe_dump(config_data), encoding="utf-8")

        cfg = AppConfig.load(config_file)
        assert cfg.claude.allowed_tools == ["read", "write", "bash"]

    def test_load_none_config(self, tmp_path):
        """Test loading config file with null/None content."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text("null", encoding="utf-8")

        cfg = AppConfig.load(config_file)
        # Should use all defaults
        assert cfg.orchestrator.max_agents == 4
        assert cfg.claude.cli == "claude"

    def test_load_preserves_types(self, tmp_path):
        """Test that loading preserves data types correctly."""
        config_file = tmp_path / "config.yaml"
        config_data = {
            "orchestrator": {
                "max_agents": 10,  # int
                "minimize_human_in_loop": False,  # bool
            },
            "slack": {
                "enabled": True,  # bool
            },
        }
        config_file.write_text(yaml.safe_dump(config_data), encoding="utf-8")

        cfg = AppConfig.load(config_file)
        assert isinstance(cfg.orchestrator.max_agents, int)
        assert isinstance(cfg.orchestrator.minimize_human_in_loop, bool)
        assert isinstance(cfg.slack.enabled, bool)

    def test_load_invalid_yaml_raises(self, tmp_path):
        """Test that loading invalid YAML raises an error."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text("invalid: yaml: content:", encoding="utf-8")

        with pytest.raises(yaml.YAMLError):
            AppConfig.load(config_file)

    def test_load_nonexistent_file_raises(self, tmp_path):
        """Test that loading nonexistent file raises an error."""
        config_file = tmp_path / "nonexistent.yaml"

        with pytest.raises(FileNotFoundError):
            AppConfig.load(config_file)

    def test_model_validation(self, tmp_path):
        """Test that Pydantic validation works on loaded config."""
        config_file = tmp_path / "config.yaml"
        config_data = {
            "orchestrator": {
                "max_agents": "not_a_number",  # Invalid type
            },
        }
        config_file.write_text(yaml.safe_dump(config_data), encoding="utf-8")

        with pytest.raises(Exception):  # Pydantic validation error
            AppConfig.load(config_file)

    def test_env_var_in_list(self, tmp_path, monkeypatch):
        """Test environment variable expansion in list values."""
        monkeypatch.setenv("CUSTOM_ARG", "--custom-flag")

        config_file = tmp_path / "config.yaml"
        config_data = {
            "codex": {
                "worker_args": ["--json", "${CUSTOM_ARG}"],
            },
        }
        config_file.write_text(yaml.safe_dump(config_data), encoding="utf-8")

        cfg = AppConfig.load(config_file)
        assert cfg.codex.worker_args == ["--json", "--custom-flag"]

    def test_env_var_in_nested_dict(self, tmp_path, monkeypatch):
        """Test environment variable expansion in deeply nested structures."""
        monkeypatch.setenv("NESTED_VALUE", "expanded")

        config_file = tmp_path / "config.yaml"
        # Create structure where string is nested
        config_data = {
            "orchestrator": {
                "state_dir": "${NESTED_VALUE}_state",
            },
        }
        config_file.write_text(yaml.safe_dump(config_data), encoding="utf-8")

        cfg = AppConfig.load(config_file)
        assert cfg.orchestrator.state_dir == "expanded_state"
