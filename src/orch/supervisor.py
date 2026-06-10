from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from datetime import datetime, timezone
from typing import List, Optional, Dict, Set
import re
import subprocess
import json
import time

from .state import Plan, PlanTask, Registry, AgentSession, Event
from .runstore import RunStore
from .events import EventWriter
from .progress import ProgressWriter
from .tmux import TmuxManager
from .researcher import extract_failure_signature
from .skills import relevant_skill_files
from .memory import MemoryManager


@dataclass
class ToolConfig:
    claude_cli: str = "claude"
    codex_cli: str = "codex"
    codex_worker_args: List[str] | None = None
    codex_research_args: List[str] | None = None
    failure_duplicate_threshold: int = 2


class Supervisor:
    """Coordinates planning, spawning tmux windows, and monitoring workers.

    This skeleton focuses on the *orchestration primitives* and run-state durability.
    You can swap in your preferred planner logic (Claude Code headless call) later.
    """

    def __init__(
        self,
        repo_root: Path,
        store: RunStore,
        tmux: TmuxManager,
        tools: ToolConfig,
        slack_client=None,
        memory: MemoryManager | None = None,
    ):
        self.repo_root = repo_root
        self.store = store
        self.tmux = tmux
        self.tools = tools
        self.slack = slack_client
        self.memory = memory

    def _writers(self, run_id: str):
        run_root = self.store.run_root(run_id)
        ev = EventWriter(run_root / "events.ndjson")
        pw = ProgressWriter(run_root / "progress")
        return run_root, ev, pw

    def create_simple_plan(self, run_id: str, instruction: str) -> Plan:
        """MVP planner.
        Replace with Claude Code headless planning that outputs Plan JSON using schemas.
        """
        tasks = [
            PlanTask(
                id="t1",
                title="Initial analysis",
                goal=f"Analyze the repo and identify steps for: {instruction}",
                paths=["."],
                worker="codex",
                risk="low",
                acceptance=["Write findings to artifacts/analysis.md"],
            ),
            PlanTask(
                id="t2",
                title="Implement changes",
                goal="Implement required code changes and run tests",
                paths=["."],
                worker="codex",
                risk="medium",
                acceptance=["All targeted tests pass"],
            ),
        ]
        return Plan(run_id=run_id, created_at=datetime.now(timezone.utc).astimezone(), tasks=tasks)

    def start_run(self, instruction: str, slack_channel: Optional[str] = None) -> str:
        meta = self.store.create_run(instruction, slack_channel=slack_channel)
        run_id = meta.run_id
        run_root, ev, pw = self._writers(run_id)

        pw.write_supervisor(
            phase="INIT",
            summary=f"Created run `{run_id}` for instruction: {instruction}",
            next_steps=["Create plan", "Spawn tmux session", "Start workers"],
            blockers=[],
        )
        ev.append_simple(run_id, "supervisor", "run_created", {"instruction": instruction})

        # Inject memory context from past runs
        memory_context = ""
        if self.memory:
            try:
                project = self.repo_root.name
                memory_context = self.memory.build_context(instruction, project=project)
                if memory_context:
                    ev.append_simple(run_id, "supervisor", "memory_context_loaded", {
                        "chars": len(memory_context),
                        "project": project,
                    })
                    # Write memory context to artifacts for worker consumption
                    ctx_path = run_root / "artifacts" / "memory_context.md"
                    ctx_path.write_text(memory_context, encoding="utf-8")
            except Exception as exc:
                ev.append_simple(run_id, "supervisor", "memory_context_error", {"error": str(exc)})

        # Planning
        plan = self.generate_plan_via_claude(run_id, instruction)
        self.store.write_plan(plan)
        ev.append_simple(run_id, "supervisor", "plan_created", {"tasks": len(plan.tasks)})
        pw.write_supervisor(
            phase="PLAN",
            summary=f"Plan created with {len(plan.tasks)} tasks.",
            next_steps=["Spawn tmux session", "Launch workers"],
            blockers=[],
        )

        # Check if approval is required (check for high-risk tasks or requires_approval flag)
        needs_approval = any(t.requires_approval or t.risk == "high" for t in plan.tasks)

        if needs_approval and self.slack and slack_channel:
            # Generate plan summary for approval
            plan_summary = self._generate_plan_summary(plan)

            # Request approval via Slack
            ev.append_simple(run_id, "supervisor", "approval_requested", {"channel": slack_channel})
            pw.write_supervisor(
                phase="APPROVAL",
                summary="Waiting for approval via Slack...",
                next_steps=["Await approval decision"],
                blockers=["Human approval required"],
            )

            approval_decision = self.slack.request_approval(slack_channel, plan_summary, run_id)
            ev.append_simple(run_id, "supervisor", "approval_response", {"decision": approval_decision})

            if approval_decision == "rejected":
                pw.write_supervisor(
                    phase="REJECTED",
                    summary="Plan rejected by user",
                    next_steps=[],
                    blockers=["User rejected the plan"],
                )
                ev.append_simple(run_id, "supervisor", "run_failed", {"reason": "Plan rejected"})
                if self.slack and slack_channel:
                    self.slack.post_completion_notification(slack_channel, run_id, run_root)
                return run_id
            elif approval_decision == "modify":
                pw.write_supervisor(
                    phase="MODIFY",
                    summary="Plan modification requested",
                    next_steps=["User should provide modified instructions"],
                    blockers=["Awaiting plan modification"],
                )
                ev.append_simple(run_id, "supervisor", "run_paused", {"reason": "Modification requested"})
                return run_id

            # If approved, continue
            pw.write_supervisor(
                phase="APPROVED",
                summary="Plan approved. Proceeding with execution.",
                next_steps=["Spawn tmux session", "Launch workers"],
                blockers=[],
            )

        # Start progress streaming if Slack is configured
        if self.slack and slack_channel:
            self.slack.start_progress_streaming(slack_channel, run_id, run_root, interval=30)

        # tmux session
        session = f"orch_{run_id}"
        self.tmux.ensure_session(session=session, window="supervisor")
        ev.append_simple(run_id, "supervisor", "tmux_session_ready", {"session": session})

        # Registry
        reg = Registry(run_id=run_id, session_name=session, agents=[])
        self.store.write_registry(reg)

        # Spawn workers up to max tasks (simple)
        self._spawn_workers(run_id, plan, max_agents=2)

        pw.write_supervisor(
            phase="SPAWN",
            summary="Workers launched. Entering monitoring loop.",
            next_steps=["Monitor worker progress", "Wait for completion"],
            blockers=[],
        )
        ev.append_simple(run_id, "supervisor", "execution_started", {})

        # Monitor workers until completion or failure
        all_succeeded = self.monitor_workers(run_id)

        # Transition based on monitoring results
        if all_succeeded:
            # All workers succeeded - move to VERIFY phase
            verify_passed = self.run_verify_phase(run_id)
            if verify_passed:
                # Run evolution phase to extract lessons
                self.run_evolve_phase(run_id)
                self.complete_run(run_id, status="success")
            else:
                self.complete_run(run_id, status="failed")
        else:
            # Some workers failed
            self.complete_run(run_id, status="failed")

        return run_id

    def _spawn_workers(self, run_id: str, plan: Plan, max_agents: int) -> None:
        run_root, ev, pw = self._writers(run_id)
        reg = self.store.read_registry(run_id)
        session = reg.session_name

        # Ensure worker runner exists (it's in this package, but run in repo root)
        # We'll invoke: python -m orch.worker_runner --run-id ... --task-id ...
        for idx, task in enumerate(plan.tasks[:max_agents], start=1):
            agent_id = f"agent_{idx:02d}"
            window = agent_id
            if window not in self.tmux.list_windows(session):
                self.tmux.new_window(session, window)

            # Write task spec file
            task_path = run_root / "artifacts" / f"{task.id}.task.json"
            task_path.write_text(task.model_dump_json(indent=2), encoding="utf-8")

            cmd = (
                f"cd '{self.repo_root}' && "
                f"python -m orch.worker_runner "
                f"--run-id '{run_id}' --task-id '{task.id}' "
                f"--task-file '{task_path.as_posix()}' "
                f"| tee -a '{(run_root / 'logs' / f'{agent_id}.log').as_posix()}'"
            )
            self.tmux.send(session, window, cmd)

            reg.agents.append(AgentSession(agent_id=agent_id, tmux_window=window, task_id=task.id, status="running"))
            pw.write_agent(agent_id, "running", f"Started task {task.id}: {task.title}", last_cmd=cmd)
            ev.append_simple(run_id, agent_id, "task_started", {"task_id": task.id, "title": task.title})

        self.store.write_registry(reg)

    def _read_events(self, events_path: Path) -> List[Event]:
        """Read all events from the NDJSON file."""
        if not events_path.exists():
            return []

        events = []
        with events_path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                    # Parse ISO datetime string back to datetime
                    data["ts"] = datetime.fromisoformat(data["ts"])
                    events.append(Event.model_validate(data))
                except (json.JSONDecodeError, ValueError) as e:
                    # Skip malformed lines
                    continue
        return events

    def _check_window_alive(self, session: str, window: str) -> bool:
        """Check if a tmux window still exists."""
        windows = self.tmux.list_windows(session)
        return window in windows

    def monitor_workers(
        self,
        run_id: str,
        poll_interval: float = 2.0,
        timeout_seconds: Optional[float] = 3600.0,
    ) -> bool:
        """Monitor running workers until all complete or fail.

        Returns True if all workers completed successfully, False otherwise.

        This method:
        - Polls events.ndjson for worker_done/worker_failed events
        - Checks if worker tmux windows are still alive
        - Updates registry with task statuses
        - Handles timeouts for unresponsive workers
        - Returns when all workers are done or failed
        """
        run_root, ev, pw = self._writers(run_id)
        events_path = run_root / "events.ndjson"
        reg = self.store.read_registry(run_id)

        # Track which tasks we've seen events for
        completed_tasks: Set[str] = set()
        failed_tasks: Set[str] = set()

        # Map task_id to agent_id for quick lookup
        task_to_agent: Dict[str, str] = {
            agent.task_id: agent.agent_id
            for agent in reg.agents
            if agent.task_id
        }

        start_time = time.time()

        while True:
            # Check timeout
            if timeout_seconds and (time.time() - start_time) > timeout_seconds:
                ev.append_simple(run_id, "supervisor", "monitoring_timeout", {
                    "timeout_seconds": timeout_seconds,
                    "completed": len(completed_tasks),
                    "failed": len(failed_tasks),
                })
                pw.write_supervisor(
                    phase="FAILED",
                    summary=f"Worker monitoring timed out after {timeout_seconds}s",
                    next_steps=["Review logs", "Kill stalled workers"],
                    blockers=["Timeout reached"],
                )
                return False

            # Read events and look for worker status updates
            events = self._read_events(events_path)

            for event in events:
                if event.event == "worker_done":
                    task_id = event.data.get("task_id")
                    if task_id and task_id not in completed_tasks:
                        completed_tasks.add(task_id)

                        # Update registry
                        agent_id = task_to_agent.get(task_id)
                        if agent_id:
                            for agent in reg.agents:
                                if agent.agent_id == agent_id:
                                    agent.status = "done"
                                    agent.last_heartbeat = event.ts
                                    break

                            pw.write_agent(agent_id, "done", f"Task {task_id} completed successfully")

                elif event.event == "worker_failed":
                    task_id = event.data.get("task_id")
                    if task_id and task_id not in failed_tasks:
                        failed_tasks.add(task_id)

                        # Update registry
                        agent_id = task_to_agent.get(task_id)
                        if agent_id:
                            for agent in reg.agents:
                                if agent.agent_id == agent_id:
                                    agent.status = "failed"
                                    agent.last_heartbeat = event.ts
                                    break

                            error = event.data.get("error", "Unknown error")
                            pw.write_agent(agent_id, "failed", f"Task {task_id} failed: {error}")

            # Check if workers are still alive (tmux windows exist)
            session = reg.session_name
            for agent in reg.agents:
                if agent.status == "running" and agent.task_id:
                    # If we haven't seen a completion event, check if window is still alive
                    if not self._check_window_alive(session, agent.tmux_window):
                        # Window died without sending an event
                        if agent.task_id not in completed_tasks and agent.task_id not in failed_tasks:
                            failed_tasks.add(agent.task_id)
                            agent.status = "failed"
                            agent.last_heartbeat = datetime.now(timezone.utc).astimezone()

                            pw.write_agent(agent.agent_id, "failed", f"Worker window {agent.tmux_window} disappeared")
                            ev.append_simple(run_id, agent.agent_id, "worker_crashed", {
                                "task_id": agent.task_id,
                                "window": agent.tmux_window,
                            })

            # Write updated registry
            self.store.write_registry(reg)

            # Check if all workers are done
            all_tasks = {agent.task_id for agent in reg.agents if agent.task_id}
            finished_tasks = completed_tasks | failed_tasks

            if all_tasks and all_tasks.issubset(finished_tasks):
                # All workers have finished
                all_succeeded = len(failed_tasks) == 0

                if all_succeeded:
                    pw.write_supervisor(
                        phase="VERIFY",
                        summary=f"All {len(completed_tasks)} workers completed successfully",
                        next_steps=["Run acceptance tests", "Verify results"],
                        blockers=[],
                    )
                    ev.append_simple(run_id, "supervisor", "all_workers_done", {
                        "completed": len(completed_tasks),
                    })
                else:
                    pw.write_supervisor(
                        phase="FAILED",
                        summary=f"{len(failed_tasks)} worker(s) failed, {len(completed_tasks)} succeeded",
                        next_steps=["Review failure logs", "Retry or escalate"],
                        blockers=[f"Failed tasks: {list(failed_tasks)}"],
                    )
                    ev.append_simple(run_id, "supervisor", "workers_failed", {
                        "failed": len(failed_tasks),
                        "completed": len(completed_tasks),
                        "failed_tasks": list(failed_tasks),
                    })

                return all_succeeded

            # Update progress with current status
            running_count = sum(1 for agent in reg.agents if agent.status == "running")
            if running_count > 0:
                pw.write_supervisor(
                    phase="EXECUTE",
                    summary=f"Monitoring: {running_count} running, {len(completed_tasks)} done, {len(failed_tasks)} failed",
                    next_steps=["Wait for workers to complete"],
                    blockers=[],
                )

            # Sleep before next poll
            time.sleep(poll_interval)


    def record_test_failure(self, run_id: str, output: str) -> Optional[str]:
        """Example hook: call this when a test run fails to check duplicate failures.

        Returns the fingerprint if research should be triggered, None otherwise.
        """
        run_root, ev, pw = self._writers(run_id)
        sig = extract_failure_signature(output)
        if not sig:
            return None
        # store signature history in artifacts
        hist_path = run_root / "artifacts" / "failure_signatures.txt"
        hist = hist_path.read_text(encoding="utf-8").splitlines() if hist_path.exists() else []
        hist.append(sig.fingerprint)
        hist_path.write_text("\n".join(hist), encoding="utf-8")

        # count duplicates
        count = sum(1 for x in hist if x == sig.fingerprint)
        ev.append_simple(run_id, "supervisor", "test_failed", {"signature": sig.fingerprint, "count": count})

        # trigger research if threshold reached
        threshold = self.tools.failure_duplicate_threshold
        if count >= threshold:
            ev.append_simple(run_id, "supervisor", "research_escalation_triggered", {"signature": sig.fingerprint, "count": count})
            if self.memory:
                try:
                    self.memory.record_escalated_failure(sig.fingerprint, run_id=run_id, detail=sig.name)
                    # V6-502: a fix learned from an earlier run short-circuits
                    # re-research — recall it instead of spawning a researcher.
                    known_fix = self.memory.recall_failure_fix(sig.fingerprint)
                except Exception:
                    known_fix = None
                if known_fix:
                    ev.append_simple(
                        run_id,
                        "supervisor",
                        "known_fix_recalled",
                        {"signature": sig.fingerprint, "fix": known_fix[:500]},
                    )
                    return sig.fingerprint
            # spawn research task (fingerprints can contain path separators —
            # e.g. "tests/test_example.py::test_foo" — so sanitize for use in
            # filenames and tmux window names)
            safe_fragment = re.sub(r"[^A-Za-z0-9_.-]", "_", sig.fingerprint[:16])
            research_id = f"research_{safe_fragment}"
            self.spawn_research_task(run_id, sig, research_id)
            return sig.fingerprint
        return None

    def spawn_research_task(self, run_id: str, failure_sig, research_id: str) -> None:
        """Spawn a research-focused Codex worker to investigate test failure root cause.

        Args:
            run_id: Current run ID
            failure_sig: FailureSignature object with failure details
            research_id: Unique ID for the research task
        """
        from .researcher import FailureSignature

        run_root, ev, pw = self._writers(run_id)
        reg = self.store.read_registry(run_id)
        session = reg.session_name

        # Build research prompt
        prompt = f"""RESEARCH TASK: Investigate repeated test failure

FAILURE SIGNATURE:
- Test: {failure_sig.name}
- Fingerprint: {failure_sig.fingerprint}

OBJECTIVE:
You are a research agent investigating why this test keeps failing. Your goal is to:
1. Search the codebase for the failing test and related code
2. Analyze recent changes that might have caused the failure
3. Search online documentation/issues for similar failures (if applicable)
4. Identify the root cause and propose a fix strategy

DELIVERABLES:
- Write findings to artifacts/research_{research_id}.md
- Include:
  - Root cause analysis
  - Relevant code snippets
  - Proposed fix approach
  - Any blocking issues or unknowns

CONSTRAINTS:
- Use search/grep tools extensively
- Do NOT attempt to fix the code yet
- Focus on understanding the problem deeply
"""

        # Create research window
        window = f"research_{research_id[:8]}"
        if window not in self.tmux.list_windows(session):
            self.tmux.new_window(session, window)

        # Get research args from config or use defaults
        research_args = self.tools.codex_research_args or ["--json", "--search"]
        args_str = " ".join(research_args)

        # Build command to invoke codex with research args
        prompt_file = run_root / "artifacts" / f"{research_id}_prompt.txt"
        prompt_file.parent.mkdir(parents=True, exist_ok=True)
        prompt_file.write_text(prompt, encoding="utf-8")

        log_file = run_root / "logs" / f"{research_id}.log"
        log_file.parent.mkdir(parents=True, exist_ok=True)

        cmd = (
            f"cd '{self.repo_root}' && "
            f"{self.tools.codex_cli} {args_str} -p \"$(cat '{prompt_file.as_posix()}')\" "
            f"| tee -a '{log_file.as_posix()}'"
        )

        self.tmux.send(session, window, cmd)

        # Update registry
        reg.agents.append(AgentSession(
            agent_id=research_id,
            tmux_window=window,
            task_id=None,
            status="running"
        ))
        self.store.write_registry(reg)

        # Log events
        ev.append_simple(run_id, "supervisor", "research_started", {
            "research_id": research_id,
            "signature": failure_sig.fingerprint,
            "window": window
        })
        pw.write_agent(research_id, "running", f"Researching failure: {failure_sig.name}", last_cmd=cmd)

    def complete_run(self, run_id: str, status: str = "success") -> None:
        """Mark a run as complete and send notifications."""
        run_root, ev, pw = self._writers(run_id)

        # Record completion event
        event_name = "run_completed" if status == "success" else "run_failed"
        ev.append_simple(run_id, "supervisor", event_name, {"status": status})

        # Update supervisor progress
        pw.write_supervisor(
            phase="DONE" if status == "success" else "FAILED",
            summary=f"Run {status}.",
            next_steps=[],
            blockers=[],
        )

        # Send Slack notification if configured
        run_yaml_path = run_root / "run.yaml"
        if run_yaml_path.exists():
            import yaml
            run_meta = yaml.safe_load(run_yaml_path.read_text(encoding='utf-8'))
            slack_channel = run_meta.get("slack_channel")

            if self.slack and slack_channel:
                self.slack.post_completion_notification(slack_channel, run_id, run_root)

        # Capture run outcome into local memory
        if self.memory:
            try:
                meta = self.store.read_run_meta(run_id)
                summary_path = run_root / "artifacts" / "run_summary.txt"
                learnings = summary_path.read_text(encoding="utf-8") if summary_path.exists() else ""
                self.memory.add_run_summary(
                    run_id=run_id,
                    instruction=meta.instruction,
                    outcome=status,
                    learnings=learnings[:2000],
                )
                ev.append_simple(run_id, "supervisor", "memory_captured", {"run_id": run_id})
            except Exception as exc:
                ev.append_simple(run_id, "supervisor", "memory_capture_error", {"error": str(exc)})

    def build_worker_prompt(self, run_id: str, task: PlanTask) -> str:
        """Compose a strict worker prompt with skills injected."""
        repo_skills = relevant_skill_files(self.repo_root, task.paths)
        skills_text = ""
        for f in repo_skills:
            skills_text += f"\n\n---\nSKILL FILE: {f.relative_to(self.repo_root)}\n" + f.read_text(encoding="utf-8")

        # Inject memory context if available
        memory_block = ""
        if self.memory:
            try:
                relevant = self.memory.search(task.goal, project=self.repo_root.name, limit=5)
                if relevant:
                    lines = ["RELEVANT PAST CONTEXT (from local memory):"]
                    for m in relevant:
                        display = m.get("summary") or m["content"][:300]
                        lines.append(f"- [{m['kind']}] {display}")
                    memory_block = chr(10).join(lines) + chr(10)
            except Exception:
                pass

        return f"""You are a Codex worker agent.

GOAL:
{task.goal}

TARGET PATHS:
{task.paths}

CONSTRAINTS:
- Do not change unrelated files.
- Keep edits minimal and well-reasoned.
- Run required commands and report results.

ACCEPTANCE:
{task.acceptance}

OUTPUT FORMAT (MUST FOLLOW):
- Status: success|fail
- Summary
- Changed files
- Commands run + results
- Next steps / blockers

{skills_text}

{memory_block}"""

    def run_verify_phase(self, run_id: str, max_retries: int = 2) -> bool:
        """Run verification/acceptance tests after worker completion.

        Returns True if tests pass, False if they fail after retries.
        """
        run_root, ev, pw = self._writers(run_id)
        plan = self.store.read_plan(run_id)

        # Find verification tasks
        verify_tasks = [t for t in plan.tasks if t.task_type == "verify"]

        if not verify_tasks:
            # No explicit verify tasks - check if any acceptance criteria are test commands
            verify_tasks = [t for t in plan.tasks if any("test" in a.lower() for a in t.acceptance)]

        if not verify_tasks:
            ev.append_simple(run_id, "supervisor", "verify_skipped", {"reason": "No verification tasks found"})
            pw.write_supervisor(
                phase="VERIFY",
                summary="No verification tasks defined. Skipping verification phase.",
                next_steps=["Proceed to EVOLVE"],
                blockers=[],
            )
            return True

        ev.append_simple(run_id, "supervisor", "verify_start", {"tasks": len(verify_tasks)})
        pw.write_supervisor(
            phase="VERIFY",
            summary=f"Starting verification phase with {len(verify_tasks)} test task(s).",
            next_steps=["Run verification tests", "Analyze results"],
            blockers=[],
        )

        # Run each verification task
        session = self.store.read_registry(run_id).session_name
        all_passed = True

        for verify_task in verify_tasks:
            # Create verification worker window
            window = "verify"
            if window not in self.tmux.list_windows(session):
                self.tmux.new_window(session, window)

            # Build test command from acceptance criteria or goal
            test_cmd = self._extract_test_command(verify_task)

            # Save verification output
            log_file = run_root / "logs" / "verify.log"
            cmd = f"cd '{self.repo_root}' && {test_cmd} 2>&1 | tee '{log_file.as_posix()}'"

            ev.append_simple(run_id, "supervisor", "verify_test_running", {
                "task_id": verify_task.id,
                "command": test_cmd
            })

            self.tmux.send(session, window, cmd)

            # Wait for test completion (simple polling - in production use better wait mechanism)
            import time
            time.sleep(2)  # Basic wait - should be improved with proper completion detection

            # Read test results
            test_output = log_file.read_text(encoding="utf-8") if log_file.exists() else ""
            test_passed = self._check_test_success(test_output, test_cmd)

            verify_task.status = "done" if test_passed else "failed"
            verify_task.test_results = {
                "passed": test_passed,
                "output": test_output[:1000],  # truncate for storage
                "command": test_cmd
            }

            if not test_passed:
                all_passed = False
                ev.append_simple(run_id, "supervisor", "verify_fail", {
                    "task_id": verify_task.id,
                    "command": test_cmd
                })

                # Record failure signature for potential research escalation
                sig = self.record_test_failure(run_id, test_output)
                if sig:
                    pw.write_supervisor(
                        phase="VERIFY",
                        summary=f"Verification failed: {verify_task.title}. Duplicate failure detected.",
                        next_steps=["Consider research escalation", "Review failure patterns"],
                        blockers=[f"Test failure signature: {sig}"],
                    )
            else:
                ev.append_simple(run_id, "supervisor", "verify_pass", {"task_id": verify_task.id})

        # Update plan with test results
        self.store.write_plan(plan)

        if all_passed:
            ev.append_simple(run_id, "supervisor", "verify_complete", {"status": "success"})
            pw.write_supervisor(
                phase="VERIFY",
                summary="All verification tests passed successfully.",
                next_steps=["Proceed to EVOLVE phase"],
                blockers=[],
            )
            return True
        else:
            ev.append_simple(run_id, "supervisor", "verify_complete", {"status": "failed"})
            pw.write_supervisor(
                phase="VERIFY",
                summary="Verification tests failed. Review logs for details.",
                next_steps=["Check logs/verify.log", "Consider re-planning if retries exhausted"],
                blockers=["Test failures detected"],
            )
            return False

    def _extract_test_command(self, task: PlanTask) -> str:
        """Extract test command from task acceptance criteria or goal."""
        # Look for command-like patterns in acceptance criteria
        for criterion in task.acceptance:
            if any(keyword in criterion.lower() for keyword in ["pytest", "npm test", "python -m", "run"]):
                return criterion

        # Default based on common patterns
        if "pytest" in task.goal.lower():
            return "pytest"
        elif "npm" in task.goal.lower() or "jest" in task.goal.lower():
            return "npm test"
        else:
            return "pytest -v"  # sensible default

    def _check_test_success(self, output: str, command: str) -> bool:
        """Heuristically determine if tests passed based on output."""
        output_lower = output.lower()

        # Check for common failure indicators
        fail_indicators = ["failed", "error", "failure", "traceback", "exception"]
        success_indicators = ["passed", "ok", "success", "all tests passed"]

        # pytest patterns
        if "pytest" in command:
            if "failed" in output_lower or "error" in output_lower:
                return False
            if "passed" in output_lower:
                return True

        # npm/jest patterns
        if "npm test" in command or "jest" in command:
            if "failed" in output_lower:
                return False
            if "pass" in output_lower:
                return True

        # General heuristic: more success than failure indicators
        fail_count = sum(1 for ind in fail_indicators if ind in output_lower)
        success_count = sum(1 for ind in success_indicators if ind in output_lower)

        return success_count > fail_count if (success_count + fail_count) > 0 else True

    def run_evolve_phase(self, run_id: str) -> None:
        """Extract lessons learned and write skill files based on run outcomes."""
        run_root, ev, pw = self._writers(run_id)
        plan = self.store.read_plan(run_id)

        ev.append_simple(run_id, "supervisor", "evolve_start", {})
        pw.write_supervisor(
            phase="EVOLVE",
            summary="Starting evolution phase: extracting lessons and writing skills.",
            next_steps=["Analyze completed tasks", "Generate skills", "Write summaries"],
            blockers=[],
        )

        # Analyze successful patterns
        successful_tasks = [t for t in plan.tasks if t.status == "done"]
        failed_tasks = [t for t in plan.tasks if t.status == "failed"]

        # Collect insights
        insights = {
            "successful_patterns": [],
            "failure_patterns": [],
            "files_modified": set(),
            "commands_used": set(),
            "paths_affected": set(),
        }

        for task in successful_tasks:
            insights["files_modified"].update(task.files_changed)
            insights["commands_used"].update(task.commands_run)
            insights["paths_affected"].update(task.paths)
            if task.result_summary:
                insights["successful_patterns"].append({
                    "task": task.title,
                    "summary": task.result_summary
                })

        for task in failed_tasks:
            if task.error_msg:
                insights["failure_patterns"].append({
                    "task": task.title,
                    "error": task.error_msg
                })

        # Generate skills for affected directories
        from .skills import write_claude_directory_skill, write_codex_guidance

        skills_written = []
        for path in insights["paths_affected"]:
            if path == ".":
                continue  # Skip root-level generic paths

            # Generate Claude skill
            skill_content = self._generate_skill_content(path, insights, plan)
            if skill_content:
                skill_file = write_claude_directory_skill(
                    self.repo_root,
                    path,
                    f"SKILL_{datetime.now().strftime('%Y%m%d')}.md",
                    skill_content
                )
                skills_written.append(str(skill_file.relative_to(self.repo_root)))

                # Generate Codex guidance
                guidance_content = self._generate_codex_guidance(path, insights, plan)
                if guidance_content:
                    guidance_file = write_codex_guidance(
                        self.repo_root,
                        path,
                        f"GUIDANCE_{datetime.now().strftime('%Y%m%d')}.md",
                        guidance_content
                    )
                    skills_written.append(str(guidance_file.relative_to(self.repo_root)))

        # Write run summary
        summary_path = run_root / "artifacts" / "run_summary.txt"
        summary_lines = [
            f"Run Summary: {run_id}",
            f"Instruction: {self.store.read_registry(run_id).run_id}",
            f"",
            f"Tasks completed: {len(successful_tasks)}/{len(plan.tasks)}",
            f"Tasks failed: {len(failed_tasks)}/{len(plan.tasks)}",
            f"",
            f"Files modified: {len(insights['files_modified'])}",
            f"Paths affected: {', '.join(insights['paths_affected'])}",
            f"",
            f"Skills written: {len(skills_written)}",
        ]
        for skill in skills_written:
            summary_lines.append(f"  - {skill}")

        summary_path.write_text("\n".join(summary_lines), encoding="utf-8")

        ev.append_simple(run_id, "supervisor", "evolve_done", {
            "skills_written": len(skills_written),
            "tasks_analyzed": len(plan.tasks)
        })

        pw.write_supervisor(
            phase="EVOLVE",
            summary=f"Evolution complete. Wrote {len(skills_written)} skill files. See artifacts/run_summary.txt",
            next_steps=["Transition to DONE"],
            blockers=[],
        )

    def _generate_skill_content(self, path: str, insights: dict, plan: Plan) -> Optional[str]:
        """Generate Claude skill content based on run insights."""
        if not insights["successful_patterns"]:
            return None

        lines = [
            f"# Skills for {path}",
            f"",
            f"## Overview",
            f"This skill was automatically generated based on successful task execution.",
            f"",
            f"## Working Patterns",
        ]

        for pattern in insights["successful_patterns"]:
            lines.append(f"### {pattern['task']}")
            lines.append(pattern['summary'])
            lines.append("")

        if insights["commands_used"]:
            lines.append("## Useful Commands")
            for cmd in sorted(insights["commands_used"]):
                lines.append(f"- `{cmd}`")
            lines.append("")

        return "\n".join(lines)

    def _generate_codex_guidance(self, path: str, insights: dict, plan: Plan) -> Optional[str]:
        """Generate Codex guidance based on run insights."""
        lines = [
            f"# Codex Guidance for {path}",
            f"",
            f"## Execution Context",
            f"Auto-generated guidance from orchestrator run.",
            f"",
        ]

        if insights["failure_patterns"]:
            lines.append("## Known Issues")
            for failure in insights["failure_patterns"]:
                lines.append(f"- {failure['task']}: {failure['error']}")
            lines.append("")

        if insights["commands_used"]:
            lines.append("## Recommended Commands")
            for cmd in sorted(insights["commands_used"]):
                lines.append(f"- {cmd}")
            lines.append("")

        return "\n".join(lines)

    def collect_worker_output(self, agent_id: str, run_id: str, task_id: str) -> Dict[str, Any]:
        """Collect and parse a worker's output from logs and events.

        Returns a dict with:
        - status: "done" | "failed" | "running"
        - summary: str
        - files_changed: List[str]
        - commands_run: List[str]
        - test_results: dict | None
        - errors: List[str]
        """
        run_root = self.store.run_root(run_id)

        result = {
            "status": "running",
            "summary": "",
            "files_changed": [],
            "commands_run": [],
            "test_results": None,
            "errors": [],
        }

        # Read agent log file
        agent_log = run_root / "logs" / f"{agent_id}.log"
        if agent_log.exists():
            log_content = agent_log.read_text(encoding="utf-8")

            # Parse JSON output if present
            json_lines = []
            for line in log_content.splitlines():
                line = line.strip()
                if line.startswith("{") and line.endswith("}"):
                    try:
                        json_lines.append(json.loads(line))
                    except json.JSONDecodeError:
                        pass

            # Extract structured data from JSON
            for jdata in json_lines:
                if "status" in jdata:
                    if jdata["status"] in ["success", "done"]:
                        result["status"] = "done"
                    elif jdata["status"] in ["fail", "failed", "error"]:
                        result["status"] = "failed"

                if "summary" in jdata:
                    result["summary"] = jdata["summary"]

                if "files_changed" in jdata:
                    result["files_changed"].extend(jdata["files_changed"])

                if "commands" in jdata:
                    result["commands_run"].extend(jdata["commands"])
                elif "commands_run" in jdata:
                    result["commands_run"].extend(jdata["commands_run"])

                if "test_results" in jdata:
                    result["test_results"] = jdata["test_results"]

                if "error" in jdata:
                    result["errors"].append(jdata["error"])
                elif "errors" in jdata:
                    result["errors"].extend(jdata["errors"])

        # Read Codex stdout/stderr if available
        codex_stdout = run_root / "logs" / f"{task_id}.codex.stdout"
        codex_stderr = run_root / "logs" / f"{task_id}.codex.stderr"

        if codex_stdout.exists():
            stdout_content = codex_stdout.read_text(encoding="utf-8")
            # Try to parse JSON from stdout
            for line in stdout_content.splitlines():
                line = line.strip()
                if line.startswith("{") and line.endswith("}"):
                    try:
                        jdata = json.loads(line)
                        if "status" in jdata:
                            if jdata["status"] in ["success", "done"]:
                                result["status"] = "done"
                            elif jdata["status"] in ["fail", "failed", "error"]:
                                result["status"] = "failed"
                        if "summary" in jdata and not result["summary"]:
                            result["summary"] = jdata["summary"]
                        if "files_changed" in jdata:
                            result["files_changed"].extend(jdata["files_changed"])
                    except json.JSONDecodeError:
                        pass

        if codex_stderr.exists():
            stderr_content = codex_stderr.read_text(encoding="utf-8")
            if stderr_content.strip():
                result["errors"].append(f"stderr: {stderr_content[:500]}")

        # Read events to check worker status
        events_path = run_root / "events.ndjson"
        if events_path.exists():
            events_content = events_path.read_text(encoding="utf-8")
            for line in events_content.splitlines():
                try:
                    ev = json.loads(line)
                    if ev.get("actor") == agent_id or ev.get("actor") == f"worker:{task_id}":
                        if ev.get("event") == "worker_done":
                            result["status"] = "done"
                        elif ev.get("event") == "worker_failed":
                            result["status"] = "failed"
                            if ev.get("data", {}).get("error"):
                                result["errors"].append(ev["data"]["error"])
                except json.JSONDecodeError:
                    pass

        # Deduplicate lists
        result["files_changed"] = list(set(result["files_changed"]))
        result["commands_run"] = list(set(result["commands_run"]))

        return result

    def merge_worker_results(self, run_id: str) -> Dict[str, Any]:
        """Merge all worker results back into the plan and generate statistics.

        Returns overall run statistics:
        - tasks_total: int
        - tasks_done: int
        - tasks_failed: int
        - tasks_running: int
        - files_changed: List[str] (all unique files)
        - all_tests_passed: bool
        """
        run_root, ev, pw = self._writers(run_id)

        # Load current plan and registry
        plan = self.store.read_plan(run_id)
        registry = self.store.read_registry(run_id)

        stats = {
            "tasks_total": len(plan.tasks),
            "tasks_done": 0,
            "tasks_failed": 0,
            "tasks_running": 0,
            "tasks_pending": 0,
            "files_changed": [],
            "all_tests_passed": True,
        }

        # Merge results for each task
        for task in plan.tasks:
            # Find the agent handling this task
            agent = None
            for a in registry.agents:
                if a.task_id == task.id:
                    agent = a
                    break

            if not agent:
                # Task hasn't been assigned yet
                stats["tasks_pending"] += 1
                continue

            # Collect worker output
            worker_result = self.collect_worker_output(agent.agent_id, run_id, task.id)

            # Update task with results
            if worker_result["status"] == "done":
                task.status = "done"
                stats["tasks_done"] += 1
            elif worker_result["status"] == "failed":
                task.status = "failed"
                stats["tasks_failed"] += 1
                stats["all_tests_passed"] = False
            else:
                task.status = "running"
                stats["tasks_running"] += 1

            task.result_summary = worker_result["summary"] or "No summary provided"
            task.files_changed = worker_result["files_changed"]
            task.commands_run = worker_result["commands_run"]
            task.test_results = worker_result["test_results"]

            if worker_result["errors"]:
                task.error_msg = "; ".join(worker_result["errors"])

            # Aggregate files changed
            stats["files_changed"].extend(worker_result["files_changed"])

            # Update agent status in registry
            agent.status = task.status

        # Deduplicate files
        stats["files_changed"] = list(set(stats["files_changed"]))

        # Save updated plan
        self.store.write_plan(plan)
        self.store.write_registry(registry)

        # Write event
        ev.append_simple(run_id, "supervisor", "results_merged", {
            "tasks_done": stats["tasks_done"],
            "tasks_failed": stats["tasks_failed"],
            "files_changed_count": len(stats["files_changed"]),
        })

        # Update progress
        pw.write_supervisor(
            phase="MERGE",
            summary=f"Merged results: {stats['tasks_done']} done, {stats['tasks_failed']} failed, {stats['tasks_running']} running. {len(stats['files_changed'])} files changed.",
            next_steps=["Verify acceptance criteria", "Generate final summary"],
            blockers=[f"Task {t.id} failed: {t.error_msg}" for t in plan.tasks if t.status == "failed"],
        )

        return stats

    def _generate_plan_summary(self, plan: Plan) -> str:
        """Generate a human-readable summary of the plan for approval requests."""
        lines = [
            f"# Execution Plan Summary",
            f"",
            f"Run ID: {plan.run_id}",
            f"Total Tasks: {len(plan.tasks)}",
            f"",
            f"## Tasks",
        ]

        for idx, task in enumerate(plan.tasks, start=1):
            lines.append(f"### Task {idx}: {task.title}")
            lines.append(f"- **Goal**: {task.goal}")
            lines.append(f"- **Paths**: {', '.join(task.paths)}")
            lines.append(f"- **Risk Level**: {task.risk}")
            if task.requires_approval:
                lines.append(f"- **Requires Approval**: Yes")
            if task.depends_on:
                lines.append(f"- **Dependencies**: {', '.join(task.depends_on)}")
            lines.append(f"- **Acceptance Criteria**:")
            for criterion in task.acceptance:
                lines.append(f"  - {criterion}")
            lines.append("")

        return "\n".join(lines)

    def generate_plan_via_claude(self, run_id: str, instruction: str) -> Plan:
        """Generate a plan using Claude Code CLI in headless mode.
        Falls back to simple plan if Claude CLI is unavailable or fails.
        """
        # Build prompt for Claude to generate a plan
        plan_prompt = f"""Generate a detailed execution plan for the following instruction:

{instruction}

You must respond with ONLY a valid JSON object matching this schema:
{{
  "tasks": [
    {{
      "id": "t1",
      "title": "Task title",
      "goal": "What this task should accomplish",
      "paths": ["list", "of", "relevant", "paths"],
      "depends_on": [],
      "risk": "low|medium|high",
      "requires_approval": false,
      "worker": "codex",
      "acceptance": ["List of acceptance criteria"]
    }}
  ]
}}

Break down the work into 2-5 concrete tasks. Each task should be focused and independently executable by a worker agent.
Output ONLY the JSON, no other text."""

        try:
            # Build command: claude CLI in headless mode
            cmd = [self.tools.claude_cli, "-p"]
            cmd.extend(["--output-format", "stream-json"])

            # Run with timeout
            result = subprocess.run(
                cmd,
                input=plan_prompt,
                capture_output=True,
                text=True,
                timeout=60,
                cwd=self.repo_root,
            )

            if result.returncode == 0 and result.stdout.strip():
                # Parse Claude's response - it may be stream-json format
                # Try to extract JSON from the output
                output = result.stdout.strip()

                # Try to find JSON in the output
                json_start = output.find('{')
                json_end = output.rfind('}') + 1

                if json_start >= 0 and json_end > json_start:
                    json_str = output[json_start:json_end]
                    plan_data = json.loads(json_str)

                    # Validate and build Plan
                    tasks = [PlanTask.model_validate(t) for t in plan_data.get("tasks", [])]

                    if tasks:
                        return Plan(
                            run_id=run_id,
                            created_at=datetime.now(timezone.utc).astimezone(),
                            tasks=tasks
                        )

        except (subprocess.TimeoutExpired, subprocess.CalledProcessError, json.JSONDecodeError, FileNotFoundError) as e:
            # Log the error but fall back gracefully
            print(f"Claude CLI plan generation failed ({type(e).__name__}), using fallback plan")

        # Fallback to simple plan
        return self.create_simple_plan(run_id, instruction)

    def resume_run(self, run_id: str, max_agents: int = 2) -> None:
        """Resume an existing run by re-spawning workers for incomplete tasks."""
        run_root, ev, pw = self._writers(run_id)

        # Load existing state
        meta = self.store.read_run_meta(run_id)
        plan = self.store.read_plan(run_id)
        reg = self.store.read_registry(run_id)

        pw.write_supervisor(
            phase="RESUME",
            summary=f"Resuming run `{run_id}` for instruction: {meta.instruction}",
            next_steps=["Identify incomplete tasks", "Re-spawn workers"],
            blockers=[],
        )
        ev.append_simple(run_id, "supervisor", "run_resumed", {"instruction": meta.instruction})

        # Find incomplete tasks (not in registry or not in done/failed state)
        completed_task_ids = {
            agent.task_id for agent in reg.agents
            if agent.status in ("done", "failed") and agent.task_id
        }
        incomplete_tasks = [task for task in plan.tasks if task.id not in completed_task_ids]

        if not incomplete_tasks:
            pw.write_supervisor(
                phase="RESUME",
                summary="All tasks are already complete. Nothing to resume.",
                next_steps=[],
                blockers=[],
            )
            print(f"Run {run_id}: All tasks complete, nothing to resume.")
            return

        # Ensure tmux session exists
        session = reg.session_name
        try:
            self.tmux.ensure_session(session=session, window="supervisor")
        except Exception:
            # Session might already exist
            pass

        ev.append_simple(run_id, "supervisor", "tmux_session_ready", {"session": session})

        # Remove failed/incomplete agents from registry to allow re-spawning
        reg.agents = [
            agent for agent in reg.agents
            if agent.status in ("done",)  # Keep only completed agents
        ]
        self.store.write_registry(reg)

        # Spawn workers for incomplete tasks
        incomplete_plan = Plan(run_id=run_id, created_at=plan.created_at, tasks=incomplete_tasks)
        self._spawn_workers(run_id, incomplete_plan, max_agents=max_agents)

        pw.write_supervisor(
            phase="EXECUTE",
            summary=f"Resumed with {len(incomplete_tasks)} incomplete tasks.",
            next_steps=["Monitor workers", "Verify acceptance tests"],
            blockers=[],
        )
        ev.append_simple(run_id, "supervisor", "execution_resumed", {"incomplete_tasks": len(incomplete_tasks)})

