from __future__ import annotations

import click
from pathlib import Path

from rich.console import Console
from rich.panel import Panel

from .config import AppConfig
from .cli_helpers import start_run_from_instruction
from .tmux import TmuxConfig, TmuxManager
from .runstore import RunStore
from .cli_helpers import _make_memory

console = Console()


@click.group()
def main():
    """Orchestrator CLI."""
    pass


@main.command()
@click.argument("instruction", nargs=-1, required=True)
@click.option("--repo", default=".", help="Repo path (default: current directory)")
@click.option("--config", "config_path", default="config.yaml", help="Config YAML path")
@click.option("--channel", default=None, help="Slack channel for updates (optional)")
def start(instruction, repo, config_path, channel):
    instruction_str = " ".join(instruction).strip()
    repo_root = Path(repo).resolve()
    if not (repo_root / ".git").exists():
        console.print(Panel(f"Warning: {repo_root} does not look like a git repo (no .git). Continuing anyway.", title="Note"))

    import os
    os.chdir(repo_root)

    run_id = start_run_from_instruction(instruction_str, config_path, slack_channel=channel)
    console.print(Panel(f"Started run: [bold]{run_id}[/bold]\nSession: orch_{run_id}", title="Started"))


@main.command()
@click.option("--run-id", required=True, help="Run ID to resume")
@click.option("--repo", default=".", help="Repo path (default: current directory)")
@click.option("--config", "config_path", default="config.yaml", help="Config YAML path")
@click.option("--max-agents", default=2, help="Maximum number of parallel agents")
def resume(run_id, repo, config_path, max_agents):
    """Resume an existing run by re-spawning workers for incomplete tasks."""
    from .supervisor import Supervisor, ToolConfig

    repo_root = Path(repo).resolve()
    import os
    os.chdir(repo_root)

    cfg = AppConfig.load(Path(config_path))
    store = RunStore(repo_root, state_dir=cfg.orchestrator.state_dir)
    tmux = TmuxManager(TmuxConfig(tmux_bin=cfg.orchestrator.tmux_bin, shell=cfg.orchestrator.shell))
    tools = ToolConfig(
        claude_cli=cfg.claude.cli,
        codex_cli=cfg.codex.cli,
        codex_worker_args=cfg.codex.worker_args,
        codex_research_args=cfg.codex.research_args,
    )

    run_root = store.run_root(run_id)
    if not run_root.exists():
        console.print(Panel(f"Run {run_id} not found in {store.runs_dir}", title="Error", style="red"))
        raise SystemExit(1)

    memory = _make_memory(repo_root, cfg.orchestrator.state_dir)
    sup = Supervisor(repo_root=repo_root, store=store, tmux=tmux, tools=tools, slack_client=None, memory=memory)
    sup.resume_run(run_id, max_agents=max_agents)
    console.print(Panel(f"Resumed run: [bold]{run_id}[/bold]\nSession: orch_{run_id}", title="Resumed"))


@main.command()
@click.option("--run-id", required=True, help="Run ID to check status")
@click.option("--repo", default=".", help="Repo path (default: current directory)")
@click.option("--config", "config_path", default="config.yaml", help="Config YAML path")
def status(run_id, repo, config_path):
    """Show the current status of a run."""
    from rich.table import Table

    repo_root = Path(repo).resolve()
    cfg = AppConfig.load(Path(config_path))
    store = RunStore(repo_root, state_dir=cfg.orchestrator.state_dir)

    run_root = store.run_root(run_id)
    if not run_root.exists():
        console.print(Panel(f"Run {run_id} not found in {store.runs_dir}", title="Error", style="red"))
        raise SystemExit(1)

    meta = store.read_run_meta(run_id)
    plan = store.read_plan(run_id)
    reg = store.read_registry(run_id)

    console.print(Panel(
        f"[bold]Run ID:[/bold] {run_id}\n"
        f"[bold]Instruction:[/bold] {meta.instruction}\n"
        f"[bold]Created:[/bold] {meta.created_at}\n"
        f"[bold]Repo:[/bold] {meta.repo_path}\n"
        f"[bold]Session:[/bold] {reg.session_name}",
        title="Run Info"
    ))

    table = Table(title="Tasks")
    table.add_column("ID", style="cyan")
    table.add_column("Title", style="magenta")
    table.add_column("Worker", style="green")
    table.add_column("Risk", style="yellow")
    table.add_column("Status", style="bold")

    task_status = {}
    for agent in reg.agents:
        if agent.task_id:
            task_status[agent.task_id] = agent.status

    for task in plan.tasks:
        status_str = task_status.get(task.id, "pending")
        table.add_row(task.id, task.title, task.worker, task.risk, status_str)

    console.print(table)

    agent_table = Table(title="Agents")
    agent_table.add_column("Agent ID", style="cyan")
    agent_table.add_column("Window", style="magenta")
    agent_table.add_column("Task ID", style="green")
    agent_table.add_column("Status", style="bold")

    for agent in reg.agents:
        agent_table.add_row(
            agent.agent_id,
            agent.tmux_window,
            agent.task_id or "-",
            agent.status
        )

    console.print(agent_table)

    supervisor_progress = run_root / "progress" / "supervisor.md"
    if supervisor_progress.exists():
        console.print(Panel(
            supervisor_progress.read_text(encoding="utf-8"),
            title="Latest Supervisor Progress"
        ))


@main.group()
def tmux():
    """tmux helpers."""
    pass


@tmux.command("attach")
@click.option("--run-id", required=True)
@click.option("--config", "config_path", default="config.yaml", help="Config YAML path")
def tmux_attach(run_id, config_path):
    cfg = AppConfig.load(Path(config_path))
    tm = TmuxManager(TmuxConfig(tmux_bin=cfg.orchestrator.tmux_bin, shell=cfg.orchestrator.shell))
    tm.attach(f"orch_{run_id}")


@main.group()
def slack():
    """Slack bot commands."""
    pass


@slack.command("run")
@click.option("--config", "config_path", default="config.yaml", help="Config YAML path")
def slack_run(config_path):
    cfg = AppConfig.load(Path(config_path))
    if not cfg.slack.enabled:
        console.print(Panel("Slack is disabled in config.yaml (slack.enabled=false).", title="Slack disabled"))
        raise SystemExit(1)
    from .slackbot import run_socket_mode, SlackRuntime
    rt = SlackRuntime(
        app_token=cfg.slack.app_token or "",
        bot_token=cfg.slack.bot_token or "",
        default_channel=cfg.slack.default_channel,
    )
    run_socket_mode(rt, config_path)


@main.group()
def memory():
    """Local memory commands."""
    pass


def _get_memory(repo, config_path):
    cfg = AppConfig.load(Path(config_path))
    repo_root = Path(repo).resolve()
    return _make_memory(repo_root, cfg.orchestrator.state_dir)


@memory.command("add")
@click.argument("content", nargs=-1, required=True)
@click.option("--repo", default=".", help="Repo path")
@click.option("--config", "config_path", default="config.yaml")
@click.option("--kind", default="manual", help="Memory kind (manual, observation, decision, etc.)")
@click.option("--project", default="", help="Project name (default: repo directory name)")
def memory_add(content, repo, config_path, kind, project):
    """Add a memory manually."""
    mem = _get_memory(repo, config_path)
    text = " ".join(content).strip()
    proj = project or Path(repo).resolve().name
    mid = mem.add(text, project=proj, kind=kind, source="manual")
    console.print(Panel(f"Stored memory [bold]#{mid}[/bold] ({kind})", title="Memory added"))
    mem.close()


@memory.command("search")
@click.argument("query", nargs=-1, required=True)
@click.option("--repo", default=".", help="Repo path")
@click.option("--config", "config_path", default="config.yaml")
@click.option("--limit", default=10, help="Max results")
def memory_search(query, repo, config_path, limit):
    """Search memories (hybrid keyword + semantic)."""
    mem = _get_memory(repo, config_path)
    q = " ".join(query).strip()
    results = mem.search(q, project=Path(repo).resolve().name, limit=limit)
    if not results:
        console.print("No memories found.")
    else:
        for r in results:
            score = f" (score: {r['score']})" if 'score' in r else ""
            display = r.get('summary') or r['content'][:200]
            console.print(f"  [bold]#{r['id']}[/bold] [{r['kind']}]{score} {display}")
    mem.close()


@memory.command("recent")
@click.option("--repo", default=".", help="Repo path")
@click.option("--config", "config_path", default="config.yaml")
@click.option("--limit", default=10, help="Max results")
@click.option("--kind", default="", help="Filter by kind")
def memory_recent(repo, config_path, limit, kind):
    """Show recent memories."""
    mem = _get_memory(repo, config_path)
    results = mem.recent(project=Path(repo).resolve().name, kind=kind, limit=limit)
    if not results:
        console.print("No memories found.")
    else:
        for r in results:
            display = r.get('summary') or r['content'][:200]
            console.print(f"  [bold]#{r['id']}[/bold] [{r['kind']}] {r['created_at']} -- {display}")
    mem.close()


@memory.command("context")
@click.argument("instruction", nargs=-1, required=True)
@click.option("--repo", default=".", help="Repo path")
@click.option("--config", "config_path", default="config.yaml")
def memory_context(instruction, repo, config_path):
    """Preview the memory context that would be injected for an instruction."""
    mem = _get_memory(repo, config_path)
    text = " ".join(instruction).strip()
    ctx = mem.build_context(text, project=Path(repo).resolve().name)
    if ctx:
        console.print(ctx)
    else:
        console.print("No relevant context found.")
    mem.close()


@memory.command("profile")
@click.argument("key")
@click.argument("value", required=False, default=None)
@click.option("--repo", default=".", help="Repo path")
@click.option("--config", "config_path", default="config.yaml")
@click.option("--kind", default="static", help="Profile kind: static or dynamic")
def memory_profile(key, value, repo, config_path, kind):
    """Get or set a profile key."""
    mem = _get_memory(repo, config_path)
    if value is None:
        v = mem.get_profile(key)
        if v:
            console.print(f"{key} = {v}")
        else:
            console.print(f"Profile key '{key}' not set.")
    else:
        mem.set_profile(key, value, kind)
        console.print(f"Set {key} = {value} ({kind})")
    mem.close()


@memory.command("stats")
@click.option("--repo", default=".", help="Repo path")
@click.option("--config", "config_path", default="config.yaml")
def memory_stats(repo, config_path):
    """Show memory store statistics."""
    mem = _get_memory(repo, config_path)
    s = mem.stats(project=Path(repo).resolve().name)
    info = (
        f"Total memories: {s['total_memories']}\n"
        f"Profiles: {s['profiles']}\n"
        f"Run summaries: {s['run_summaries']}\n"
        f"Embeddings available: {s['embeddings_available']}"
    )
    console.print(Panel(info, title="Memory Stats"))
    mem.close()
