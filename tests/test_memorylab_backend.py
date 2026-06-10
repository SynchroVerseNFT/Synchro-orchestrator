"""V6-501: MemoryLab-backed memory manager tests."""
from __future__ import annotations

from pathlib import Path

import pytest

from orch.memory import MemoryManager, create_memory_manager


def _memorylab_importable() -> bool:
    try:
        import memorylab  # noqa: F401
        return True
    except Exception:
        return False


def test_factory_sqlite_backend_returns_plain_manager(tmp_path: Path) -> None:
    mgr = create_memory_manager(tmp_path / "memory.db", backend="sqlite")
    assert type(mgr) is MemoryManager
    mgr.close()


def test_factory_rejects_unknown_backend(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        create_memory_manager(tmp_path / "memory.db", backend="redis")


def test_factory_auto_never_raises(tmp_path: Path) -> None:
    mgr = create_memory_manager(tmp_path / "memory.db", backend="auto")
    assert isinstance(mgr, MemoryManager)
    mgr.close()


@pytest.mark.skipif(not _memorylab_importable(), reason="memorylab not installed")
class TestMemoryLabIntegration:
    def _manager(self, tmp_path: Path):
        from orch.memorylab_backend import MemoryLabManager

        return MemoryLabManager(
            tmp_path / "memory.db",
            use_embeddings=False,
            memorylab_db_path=tmp_path / "memorylab.db",
        )

    def test_add_dual_writes_and_search_routes_through_memorylab(self, tmp_path: Path) -> None:
        mgr = self._manager(tmp_path)
        local_id = mgr.add(
            "The deploy pipeline requires the staging smoke suite before promotion.",
            summary="staging smoke before promotion",
            project="synchroverse",
            run_id="run-001",
            kind="learning",
        )
        assert isinstance(local_id, int)

        hits = mgr.search("staging smoke promotion", limit=5)
        assert hits, "expected at least one hit"
        top = hits[0]
        assert top["match_type"] == "memorylab"
        assert "staging smoke" in top["content"]
        assert top["kind"]  # ML hits carry the tier type (episodic/semantic)
        assert top["id"]

        assert (tmp_path / "memorylab.db").exists()
        mgr.close()

    def test_local_store_still_serves_recent_and_profiles(self, tmp_path: Path) -> None:
        mgr = self._manager(tmp_path)
        mgr.add("observation one", kind="observation")
        mgr.set_profile("tone", "terse")

        recent = mgr.recent(limit=5)
        assert any("observation one" in (r.get("content") or "") for r in recent)
        assert mgr.get_profile("tone") == "terse"

        stats = mgr.stats()
        assert stats["memorylab_backend"] is True
        assert stats["total_memories"] >= 1
        mgr.close()

    def test_run_summary_round_trip(self, tmp_path: Path) -> None:
        mgr = self._manager(tmp_path)
        mgr.add_run_summary(
            "run-009",
            "fix the failing watcher tests",
            "completed: 3 tests fixed",
            "watchdog observers must be stopped before join",
        )
        hits = mgr.search("watchdog observers stopped", limit=5)
        assert hits
        assert any("watchdog" in h["content"] for h in hits)
        mgr.close()

    def test_search_falls_back_to_local_when_memorylab_empty(self, tmp_path: Path) -> None:
        from orch.memorylab_backend import MemoryLabManager

        mgr = MemoryLabManager(
            tmp_path / "memory.db",
            use_embeddings=False,
            memorylab_db_path=tmp_path / "memorylab.db",
        )
        # Write only to the LOCAL store (bypassing dual-write) to prove fallback.
        MemoryManager.add(mgr, "local-only fallback memory about tmux panes", kind="observation")
        hits = mgr.search("tmux panes fallback", limit=5)
        assert hits
        assert any("tmux panes" in h["content"] for h in hits)
        mgr.close()


# ----------------------------------------------------------------------
# V6-502: failure-signature loop (escalation -> procedural memory -> recall)
# ----------------------------------------------------------------------


def test_normalize_failure_key_strips_volatile_parts() -> None:
    from orch.memorylab_backend import normalize_failure_key

    a = normalize_failure_key("Test  FAILED at 0xDEADBEEF  run 123456")
    b = normalize_failure_key("test failed at 0x1234 run 99999")
    assert a == b == "test failed at <addr> run <n>"


@pytest.mark.skipif(not _memorylab_importable(), reason="memorylab not installed")
def test_failure_fix_learned_in_one_run_recalled_in_later_run(tmp_path: Path) -> None:
    from orch.memorylab_backend import MemoryLabManager

    fingerprint = "tests/test_watcher.py::test_observer_join - TimeoutError at 0xABC123"

    run1 = MemoryLabManager(
        tmp_path / "memory.db",
        use_embeddings=False,
        memorylab_db_path=tmp_path / "memorylab.db",
    )
    run1.record_escalated_failure(fingerprint, run_id="run-001", detail="observer join timeout")
    assert run1.learn_failure_fix(
        fingerprint,
        "Stop the watchdog observer before joining; add observer.stop() ahead of observer.join().",
        run_id="run-001",
    )
    run1.close()

    # A LATER RUN: fresh manager instance over the same MemoryLab db.
    run2 = MemoryLabManager(
        tmp_path / "memory2.db",
        use_embeddings=False,
        memorylab_db_path=tmp_path / "memorylab.db",
    )
    fix = run2.recall_failure_fix(fingerprint)
    assert fix is not None
    assert "observer.stop()" in fix
    run2.close()


def test_supervisor_skips_research_when_fix_known(tmp_path) -> None:
    from unittest.mock import Mock

    from orch.runstore import RunStore
    from orch.state import Registry
    from orch.supervisor import Supervisor, ToolConfig

    store = RunStore(tmp_path)
    mock_tmux = Mock()
    mock_tmux.list_windows.return_value = []
    memory = Mock()
    memory.recall_failure_fix.return_value = "use observer.stop() before join"

    supervisor = Supervisor(
        repo_root=tmp_path,
        store=store,
        tmux=mock_tmux,
        tools=ToolConfig(codex_cli="codex", failure_duplicate_threshold=2),
        memory=memory,
    )
    meta = store.create_run("inst")
    store.write_registry(Registry(run_id=meta.run_id, session_name="s", agents=[]))
    out = "\n    FAILED tests/test_example.py::test_foo - AssertionError\n"

    assert supervisor.record_test_failure(meta.run_id, out) is None
    spawn = Mock()
    supervisor.spawn_research_task = spawn
    result = supervisor.record_test_failure(meta.run_id, out)

    assert result is not None
    spawn.assert_not_called()
    memory.record_escalated_failure.assert_called()


def test_supervisor_spawns_research_when_no_fix_known(tmp_path) -> None:
    from unittest.mock import Mock

    from orch.runstore import RunStore
    from orch.state import Registry
    from orch.supervisor import Supervisor, ToolConfig

    store = RunStore(tmp_path)
    mock_tmux = Mock()
    mock_tmux.list_windows.return_value = []
    memory = Mock()
    memory.recall_failure_fix.return_value = None

    supervisor = Supervisor(
        repo_root=tmp_path,
        store=store,
        tmux=mock_tmux,
        tools=ToolConfig(codex_cli="codex", failure_duplicate_threshold=2),
        memory=memory,
    )
    meta = store.create_run("inst")
    store.write_registry(Registry(run_id=meta.run_id, session_name="s", agents=[]))
    out = "\n    FAILED tests/test_example.py::test_foo - AssertionError\n"

    supervisor.record_test_failure(meta.run_id, out)
    spawn = Mock()
    supervisor.spawn_research_task = spawn
    result = supervisor.record_test_failure(meta.run_id, out)

    assert result is not None
    spawn.assert_called_once()
