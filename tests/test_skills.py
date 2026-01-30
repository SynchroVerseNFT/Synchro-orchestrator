"""Tests for skills.py skill discovery and management."""
from __future__ import annotations

from pathlib import Path

import pytest

from orch.skills import (
    find_repo_root,
    relevant_skill_files,
    write_claude_directory_skill,
    write_codex_guidance,
)


class TestFindRepoRoot:
    """Test find_repo_root function."""

    def test_find_repo_root_returns_path(self, tmp_path):
        """Test find_repo_root returns Path object."""
        result = find_repo_root(str(tmp_path))
        assert isinstance(result, Path)
        assert result == tmp_path.resolve()

    def test_find_repo_root_resolves_relative_path(self, tmp_path):
        """Test find_repo_root resolves relative paths."""
        # Create subdirectory
        sub_dir = tmp_path / "subdir"
        sub_dir.mkdir()

        # Use relative path
        result = find_repo_root(str(sub_dir))
        assert result.is_absolute()


class TestRelevantSkillFiles:
    """Test relevant_skill_files function."""

    def test_no_skills_directory(self, tmp_path):
        """Test when .claude/skills directory doesn't exist."""
        result = relevant_skill_files(tmp_path, ["src/main.py"])
        assert result == []

    def test_empty_skills_directory(self, tmp_path):
        """Test when skills directory is empty."""
        skills_dir = tmp_path / ".claude" / "skills"
        skills_dir.mkdir(parents=True)

        result = relevant_skill_files(tmp_path, ["src/main.py"])
        assert result == []

    def test_global_skills_always_included(self, tmp_path):
        """Test that global skills are always included."""
        # Create global skill
        global_dir = tmp_path / ".claude" / "skills" / "global"
        global_dir.mkdir(parents=True)
        skill1 = global_dir / "general.md"
        skill1.write_text("# General skill", encoding="utf-8")

        result = relevant_skill_files(tmp_path, ["src/main.py"])
        assert len(result) == 1
        assert skill1 in result

    def test_multiple_global_skills(self, tmp_path):
        """Test multiple global skills are included."""
        global_dir = tmp_path / ".claude" / "skills" / "global"
        global_dir.mkdir(parents=True)

        skill1 = global_dir / "skill1.md"
        skill2 = global_dir / "skill2.md"
        skill1.write_text("# Skill 1", encoding="utf-8")
        skill2.write_text("# Skill 2", encoding="utf-8")

        result = relevant_skill_files(tmp_path, ["src/main.py"])
        assert len(result) == 2
        assert skill1 in result
        assert skill2 in result

    def test_directory_skill_matching(self, tmp_path):
        """Test directory-specific skills are matched."""
        # Create directory skill for src/
        src_skill_dir = tmp_path / ".claude" / "skills" / "directories" / "src"
        src_skill_dir.mkdir(parents=True)
        src_skill = src_skill_dir / "SKILL_src.md"
        src_skill.write_text("# Src skill", encoding="utf-8")

        # Should match when target path is src/
        result = relevant_skill_files(tmp_path, ["src/main.py"])
        assert src_skill in result

    def test_directory_skill_no_match(self, tmp_path):
        """Test directory skills don't match unrelated paths."""
        # Create directory skill for src/
        src_skill_dir = tmp_path / ".claude" / "skills" / "directories" / "src"
        src_skill_dir.mkdir(parents=True)
        src_skill = src_skill_dir / "SKILL_src.md"
        src_skill.write_text("# Src skill", encoding="utf-8")

        # Should not match when target path is tests/
        result = relevant_skill_files(tmp_path, ["tests/test_main.py"])
        assert src_skill not in result

    def test_nested_directory_skills(self, tmp_path):
        """Test nested directory skill matching."""
        # Create nested directory skill for src/api/
        api_skill_dir = tmp_path / ".claude" / "skills" / "directories" / "src" / "api"
        api_skill_dir.mkdir(parents=True)
        api_skill = api_skill_dir / "SKILL_api.md"
        api_skill.write_text("# API skill", encoding="utf-8")

        # Should match when target path starts with src/api/
        result = relevant_skill_files(tmp_path, ["src/api/routes.py"])
        assert api_skill in result

    def test_multiple_target_paths(self, tmp_path):
        """Test skills matching multiple target paths."""
        # Create skills for different directories
        src_dir = tmp_path / ".claude" / "skills" / "directories" / "src"
        src_dir.mkdir(parents=True)
        src_skill = src_dir / "SKILL_src.md"
        src_skill.write_text("# Src skill", encoding="utf-8")

        tests_dir = tmp_path / ".claude" / "skills" / "directories" / "tests"
        tests_dir.mkdir(parents=True)
        tests_skill = tests_dir / "SKILL_tests.md"
        tests_skill.write_text("# Tests skill", encoding="utf-8")

        # Should include both when both paths are targets
        result = relevant_skill_files(tmp_path, ["src/main.py", "tests/test_main.py"])
        assert src_skill in result
        assert tests_skill in result

    def test_skills_sorted_stable(self, tmp_path):
        """Test skills are returned in stable sorted order."""
        global_dir = tmp_path / ".claude" / "skills" / "global"
        global_dir.mkdir(parents=True)

        skill_z = global_dir / "z_skill.md"
        skill_a = global_dir / "a_skill.md"
        skill_m = global_dir / "m_skill.md"
        skill_z.write_text("Z", encoding="utf-8")
        skill_a.write_text("A", encoding="utf-8")
        skill_m.write_text("M", encoding="utf-8")

        result = relevant_skill_files(tmp_path, ["."])
        assert len(result) == 3
        # Should be sorted by path
        names = [p.name for p in result]
        assert names == sorted(names)

    def test_duplicate_skills_removed(self, tmp_path):
        """Test that duplicate skills are removed."""
        # Create skill that matches multiple paths
        src_dir = tmp_path / ".claude" / "skills" / "directories" / "src"
        src_dir.mkdir(parents=True)
        src_skill = src_dir / "SKILL_src.md"
        src_skill.write_text("# Src skill", encoding="utf-8")

        # Request multiple paths in same directory
        result = relevant_skill_files(tmp_path, ["src/main.py", "src/utils.py"])
        # Should only include the skill once
        assert result.count(src_skill) == 1

    def test_backslash_paths_work(self, tmp_path):
        """Test that Windows-style backslash paths work."""
        src_dir = tmp_path / ".claude" / "skills" / "directories" / "src"
        src_dir.mkdir(parents=True)
        src_skill = src_dir / "SKILL_src.md"
        src_skill.write_text("# Src skill", encoding="utf-8")

        # Use backslash path (Windows style)
        result = relevant_skill_files(tmp_path, [r"src\main.py"])
        assert src_skill in result

    def test_dot_path_includes_all(self, tmp_path):
        """Test that '.' path includes all skills."""
        global_dir = tmp_path / ".claude" / "skills" / "global"
        global_dir.mkdir(parents=True)
        global_skill = global_dir / "global.md"
        global_skill.write_text("Global", encoding="utf-8")

        result = relevant_skill_files(tmp_path, ["."])
        assert global_skill in result


class TestWriteClaudeDirectorySkill:
    """Test write_claude_directory_skill function."""

    def test_write_skill_creates_file(self, tmp_path):
        """Test that write_claude_directory_skill creates file."""
        result = write_claude_directory_skill(
            tmp_path, "src", "SKILL_testing.md", "# Testing skill\nWrite tests."
        )

        assert result.exists()
        assert result.parent.name == "src"
        assert result.name == "SKILL_testing.md"

    def test_write_skill_creates_directories(self, tmp_path):
        """Test that write_claude_directory_skill creates parent directories."""
        result = write_claude_directory_skill(
            tmp_path, "src/api", "SKILL_api.md", "# API skill"
        )

        expected = tmp_path / ".claude" / "skills" / "directories" / "src" / "api" / "SKILL_api.md"
        assert result == expected
        assert result.exists()
        assert result.parent.exists()

    def test_write_skill_content(self, tmp_path):
        """Test that write_claude_directory_skill writes correct content."""
        content = "# Testing Skill\n\nAlways write comprehensive tests."
        result = write_claude_directory_skill(tmp_path, "tests", "SKILL_testing.md", content)

        assert result.read_text(encoding="utf-8") == content

    def test_write_skill_overwrites_existing(self, tmp_path):
        """Test that write_claude_directory_skill overwrites existing file."""
        result = write_claude_directory_skill(tmp_path, "src", "SKILL_test.md", "Original")

        # Write again with different content
        result2 = write_claude_directory_skill(tmp_path, "src", "SKILL_test.md", "Updated")

        assert result == result2
        assert result.read_text(encoding="utf-8") == "Updated"

    def test_write_skill_returns_path(self, tmp_path):
        """Test that write_claude_directory_skill returns correct Path."""
        result = write_claude_directory_skill(tmp_path, "src", "skill.md", "Content")

        expected = tmp_path / ".claude" / "skills" / "directories" / "src" / "skill.md"
        assert result == expected


class TestWriteCodexGuidance:
    """Test write_codex_guidance function."""

    def test_write_guidance_creates_file(self, tmp_path):
        """Test that write_codex_guidance creates file."""
        result = write_codex_guidance(
            tmp_path, "src", "guidance_testing.md", "# Testing guidance"
        )

        assert result.exists()
        assert result.parent.name == "src"
        assert result.name == "guidance_testing.md"

    def test_write_guidance_creates_directories(self, tmp_path):
        """Test that write_codex_guidance creates parent directories."""
        result = write_codex_guidance(tmp_path, "src/api", "guidance.md", "# Guidance")

        expected = (
            tmp_path / ".orchestrator" / "skills" / "directories" / "src" / "api" / "guidance.md"
        )
        assert result == expected
        assert result.exists()

    def test_write_guidance_content(self, tmp_path):
        """Test that write_codex_guidance writes correct content."""
        content = "# Codex Guidance\n\nFollow these patterns."
        result = write_codex_guidance(tmp_path, "src", "patterns.md", content)

        assert result.read_text(encoding="utf-8") == content

    def test_write_guidance_different_from_claude(self, tmp_path):
        """Test that Codex guidance uses different directory from Claude skills."""
        claude_skill = write_claude_directory_skill(tmp_path, "src", "skill.md", "Claude")
        codex_guidance = write_codex_guidance(tmp_path, "src", "guidance.md", "Codex")

        # Should be in different directories
        assert ".claude" in str(claude_skill)
        assert ".orchestrator" in str(codex_guidance)
        assert claude_skill != codex_guidance

    def test_write_guidance_returns_path(self, tmp_path):
        """Test that write_codex_guidance returns correct Path."""
        result = write_codex_guidance(tmp_path, "tests", "guidance.md", "Content")

        expected = tmp_path / ".orchestrator" / "skills" / "directories" / "tests" / "guidance.md"
        assert result == expected
