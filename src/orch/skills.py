from __future__ import annotations

from pathlib import Path
from typing import List


def find_repo_root(repo_path: str) -> Path:
    return Path(repo_path).resolve()


def relevant_skill_files(repo_root: Path, target_paths: List[str]) -> List[Path]:
    """Return Claude skill files under .claude/skills/ that match target paths.
    Claude Code supports nested directory skills; we mirror that by selecting skills
    in directories that are prefixes of the task's paths.
    """
    skills_dir = repo_root / ".claude" / "skills"
    if not skills_dir.exists():
        return []
    candidates = list(skills_dir.rglob("*.md"))
    # simple heuristic: include global skills always; include directory skills if path matches
    selected: List[Path] = []
    for p in candidates:
        rel = p.relative_to(skills_dir).as_posix()
        if rel.startswith("global/"):
            selected.append(p)
            continue
        # directory-specific skills: expect paths like directories/<dir>/SKILL_*.md
        if rel.startswith("directories/"):
            # extract directory segment
            parts = rel.split("/")
            if len(parts) >= 3:
                dir_prefix = "/".join(parts[1:-1])  # everything between directories/ and filename
                for tp in target_paths:
                    if tp.replace("\\", "/").startswith(dir_prefix):
                        selected.append(p)
                        break
    # stable ordering
    return sorted(set(selected), key=lambda x: x.as_posix())


def write_claude_directory_skill(repo_root: Path, directory: str, filename: str, content: str) -> Path:
    p = repo_root / ".claude" / "skills" / "directories" / directory / filename
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


def write_codex_guidance(repo_root: Path, directory: str, filename: str, content: str) -> Path:
    p = repo_root / ".orchestrator" / "skills" / "directories" / directory / filename
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p
