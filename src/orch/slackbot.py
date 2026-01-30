from __future__ import annotations

from dataclasses import dataclass
from typing import Optional
from pathlib import Path
import threading
import time
import json
from datetime import datetime, timezone

from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler

from .cli_helpers import start_run_from_instruction


@dataclass
class SlackRuntime:
    app_token: str
    bot_token: str
    default_channel: str = "#dev"


# Global store for approval responses
_approval_responses = {}
# Global store for active progress streaming threads
_progress_threads = {}


class SlackBotClient:
    """Wrapper for Slack operations used by Supervisor."""

    def __init__(self, app: App, runtime: SlackRuntime):
        self.app = app
        self.runtime = runtime

    def request_approval(self, channel: str, plan_summary: str, run_id: str) -> str:
        """Post approval request with interactive buttons and wait for response.

        Returns: "approved", "rejected", or "modify"
        """
        # Create interactive blocks with buttons
        blocks = [
            {
                "type": "header",
                "text": {
                    "type": "plain_text",
                    "text": f"Approval Required: {run_id}"
                }
            },
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"*Plan Summary:*\n{plan_summary}"
                }
            },
            {
                "type": "divider"
            },
            {
                "type": "actions",
                "block_id": f"approval_{run_id}",
                "elements": [
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "Approve"},
                        "style": "primary",
                        "action_id": "approve_plan",
                        "value": run_id
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "Reject"},
                        "style": "danger",
                        "action_id": "reject_plan",
                        "value": run_id
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "Modify"},
                        "action_id": "modify_plan",
                        "value": run_id
                    }
                ]
            }
        ]

        # Post the approval request
        result = self.app.client.chat_postMessage(
            channel=channel,
            text=f"Approval required for run {run_id}",
            blocks=blocks
        )

        # Store the message timestamp for potential updates
        msg_ts = result["ts"]

        # Wait for approval response (polling with timeout)
        approval_key = f"{run_id}_{msg_ts}"
        timeout = 3600  # 1 hour timeout
        start_time = time.time()

        while approval_key not in _approval_responses:
            if time.time() - start_time > timeout:
                # Timeout - update message
                self.app.client.chat_update(
                    channel=channel,
                    ts=msg_ts,
                    text=f"Approval request for {run_id} timed out",
                    blocks=[
                        {
                            "type": "section",
                            "text": {
                                "type": "mrkdwn",
                                "text": f":warning: *Approval request timed out for {run_id}*"
                            }
                        }
                    ]
                )
                return "rejected"
            time.sleep(1)

        # Get the response and clean up
        response = _approval_responses.pop(approval_key)

        # Update the message to show the decision
        decision_emoji = {"approved": ":white_check_mark:", "rejected": ":x:", "modify": ":pencil2:"}
        self.app.client.chat_update(
            channel=channel,
            ts=msg_ts,
            text=f"Plan {response} for {run_id}",
            blocks=[
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"{decision_emoji.get(response, '')} *Plan {response}* for run `{run_id}`"
                    }
                }
            ]
        )

        return response

    def start_progress_streaming(self, channel: str, run_id: str, run_root: Path, interval: int = 30):
        """Start a background thread that periodically posts progress updates.

        Updates are posted to a single message (edited each time).
        """
        # Check if already streaming for this run
        if run_id in _progress_threads:
            return

        # Post initial message
        result = self.app.client.chat_postMessage(
            channel=channel,
            text=f"Progress for run {run_id}",
            blocks=[
                {
                    "type": "header",
                    "text": {
                        "type": "plain_text",
                        "text": f"Progress: {run_id}"
                    }
                },
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": "_Initializing..._"
                    }
                }
            ]
        )
        msg_ts = result["ts"]

        # Pin the message
        try:
            self.app.client.pins_add(channel=channel, timestamp=msg_ts)
        except Exception:
            pass  # Ignore if pinning fails

        def update_loop():
            while True:
                try:
                    # Check if run is complete
                    events_path = run_root / "events.ndjson"
                    is_complete = False

                    if events_path.exists():
                        with open(events_path, 'r', encoding='utf-8') as f:
                            for line in f:
                                event = json.loads(line)
                                if event.get("event") in ["run_completed", "run_failed"]:
                                    is_complete = True
                                    break

                    # Gather progress data
                    progress_data = self._gather_progress(run_root)

                    # Build blocks
                    blocks = self._build_progress_blocks(run_id, progress_data)

                    # Update message
                    self.app.client.chat_update(
                        channel=channel,
                        ts=msg_ts,
                        text=f"Progress for run {run_id}",
                        blocks=blocks
                    )

                    # Exit if complete
                    if is_complete:
                        break

                    # Sleep until next update
                    time.sleep(interval)

                except Exception as e:
                    print(f"Error in progress streaming for {run_id}: {e}")
                    time.sleep(interval)

            # Cleanup
            if run_id in _progress_threads:
                del _progress_threads[run_id]

        # Start the background thread
        thread = threading.Thread(target=update_loop, daemon=True)
        thread.start()
        _progress_threads[run_id] = thread

    def _gather_progress(self, run_root: Path) -> dict:
        """Gather progress data from run files."""
        data = {
            "status": "running",
            "tasks_total": 0,
            "tasks_completed": 0,
            "active_workers": [],
            "recent_events": []
        }

        # Read plan
        plan_path = run_root / "plan.json"
        if plan_path.exists():
            plan = json.loads(plan_path.read_text(encoding='utf-8'))
            data["tasks_total"] = len(plan.get("tasks", []))

        # Read registry for active workers
        registry_path = run_root / "registry.json"
        if registry_path.exists():
            registry = json.loads(registry_path.read_text(encoding='utf-8'))
            data["active_workers"] = [
                a["agent_id"] for a in registry.get("agents", [])
                if a.get("status") == "running"
            ]
            data["tasks_completed"] = sum(
                1 for a in registry.get("agents", [])
                if a.get("status") in ["done"]
            )

        # Read recent events
        events_path = run_root / "events.ndjson"
        if events_path.exists():
            events = []
            with open(events_path, 'r', encoding='utf-8') as f:
                for line in f:
                    events.append(json.loads(line))

            # Get last 5 events
            data["recent_events"] = events[-5:] if len(events) > 5 else events

            # Check for completion
            for event in reversed(events):
                if event.get("event") == "run_completed":
                    data["status"] = "completed"
                    break
                elif event.get("event") == "run_failed":
                    data["status"] = "failed"
                    break

        return data

    def _build_progress_blocks(self, run_id: str, data: dict) -> list:
        """Build Slack blocks for progress display."""
        # Calculate completion percentage
        completion = 0
        if data["tasks_total"] > 0:
            completion = int((data["tasks_completed"] / data["tasks_total"]) * 100)

        # Status emoji
        status_emoji = {
            "running": ":hourglass_flowing_sand:",
            "completed": ":white_check_mark:",
            "failed": ":x:"
        }

        blocks = [
            {
                "type": "header",
                "text": {
                    "type": "plain_text",
                    "text": f"Progress: {run_id}"
                }
            },
            {
                "type": "section",
                "fields": [
                    {
                        "type": "mrkdwn",
                        "text": f"*Status:*\n{status_emoji.get(data['status'], '')} {data['status'].upper()}"
                    },
                    {
                        "type": "mrkdwn",
                        "text": f"*Completion:*\n{completion}% ({data['tasks_completed']}/{data['tasks_total']} tasks)"
                    }
                ]
            }
        ]

        # Active workers
        if data["active_workers"]:
            blocks.append({
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"*Active Workers:*\n{', '.join(data['active_workers'])}"
                }
            })

        # Recent events
        if data["recent_events"]:
            events_text = "\n".join([
                f"• `{e.get('actor')}`: {e.get('event')}"
                for e in data["recent_events"]
            ])
            blocks.append({
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"*Recent Events:*\n{events_text}"
                }
            })

        blocks.append({
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": f"Last updated: <!date^{int(time.time())}^{{time}}|{datetime.now(timezone.utc).isoformat()}>"
                }
            ]
        })

        return blocks

    def post_completion_notification(self, channel: str, run_id: str, run_root: Path):
        """Post a final summary message when run completes."""
        # Gather completion data
        data = self._gather_completion_data(run_root)

        # Build completion message
        status_emoji = ":white_check_mark:" if data["status"] == "success" else ":x:"

        blocks = [
            {
                "type": "header",
                "text": {
                    "type": "plain_text",
                    "text": f"{status_emoji} Run Complete: {run_id}"
                }
            },
            {
                "type": "section",
                "fields": [
                    {
                        "type": "mrkdwn",
                        "text": f"*Status:*\n{data['status'].upper()}"
                    },
                    {
                        "type": "mrkdwn",
                        "text": f"*Duration:*\n{data['duration']}"
                    },
                    {
                        "type": "mrkdwn",
                        "text": f"*Tasks Completed:*\n{data['tasks_completed']}/{data['tasks_total']}"
                    },
                    {
                        "type": "mrkdwn",
                        "text": f"*Files Changed:*\n{data['files_changed']}"
                    }
                ]
            }
        ]

        # Add key outcomes
        if data.get("outcomes"):
            blocks.append({
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"*Key Outcomes:*\n{data['outcomes']}"
                }
            })

        self.app.client.chat_postMessage(
            channel=channel,
            text=f"Run {run_id} {data['status']}",
            blocks=blocks
        )

    def _gather_completion_data(self, run_root: Path) -> dict:
        """Gather completion data from run files."""
        data = {
            "status": "unknown",
            "duration": "N/A",
            "tasks_completed": 0,
            "tasks_total": 0,
            "files_changed": 0,
            "outcomes": ""
        }

        # Read run metadata
        run_yaml_path = run_root / "run.yaml"
        if run_yaml_path.exists():
            import yaml
            run_meta = yaml.safe_load(run_yaml_path.read_text(encoding='utf-8'))
            start_time = run_meta.get("created_at")
            if start_time:
                if isinstance(start_time, str):
                    start_time = datetime.fromisoformat(start_time)
                duration_seconds = (datetime.now(timezone.utc).astimezone() - start_time).total_seconds()
                hours = int(duration_seconds // 3600)
                minutes = int((duration_seconds % 3600) // 60)
                if hours > 0:
                    data["duration"] = f"{hours}h {minutes}m"
                else:
                    data["duration"] = f"{minutes}m"

        # Read plan
        plan_path = run_root / "plan.json"
        if plan_path.exists():
            plan = json.loads(plan_path.read_text(encoding='utf-8'))
            data["tasks_total"] = len(plan.get("tasks", []))

        # Read registry
        registry_path = run_root / "registry.json"
        if registry_path.exists():
            registry = json.loads(registry_path.read_text(encoding='utf-8'))
            data["tasks_completed"] = sum(
                1 for a in registry.get("agents", [])
                if a.get("status") in ["done"]
            )

        # Read events for status and outcomes
        events_path = run_root / "events.ndjson"
        if events_path.exists():
            events = []
            with open(events_path, 'r', encoding='utf-8') as f:
                for line in f:
                    events.append(json.loads(line))

            for event in reversed(events):
                if event.get("event") == "run_completed":
                    data["status"] = "success"
                    break
                elif event.get("event") == "run_failed":
                    data["status"] = "failed"
                    break

            # Count file changes from events
            for event in events:
                if event.get("event") in ["file_created", "file_modified", "file_deleted"]:
                    data["files_changed"] += 1

        # Read supervisor progress for outcomes
        supervisor_progress = run_root / "progress" / "supervisor.md"
        if supervisor_progress.exists():
            content = supervisor_progress.read_text(encoding='utf-8')
            # Extract summary section
            if "## Summary" in content:
                summary_start = content.index("## Summary") + len("## Summary")
                summary_end = content.find("##", summary_start)
                if summary_end == -1:
                    summary = content[summary_start:].strip()
                else:
                    summary = content[summary_start:summary_end].strip()
                data["outcomes"] = summary[:200]  # Limit to 200 chars

        return data


def build_app(runtime: SlackRuntime, config_path: str):
    app = App(token=runtime.bot_token)

    # Create the SlackBotClient
    slack_client = SlackBotClient(app, runtime)

    @app.event("app_mention")
    def handle_mention(body, say):
        text = body.get("event", {}).get("text", "")
        channel = body.get("event", {}).get("channel", runtime.default_channel)
        # basic parsing: "@bot do: <instruction>"
        if "do:" in text:
            instruction = text.split("do:", 1)[1].strip()
            run_id = start_run_from_instruction(instruction, config_path, slack_channel=channel, slack_client=slack_client)
            say(f"Started run `{run_id}` for: {instruction}")

    @app.command("/orchestrate")
    def handle_slash(ack, body, respond):
        ack()
        instruction = body.get("text", "").strip()
        channel = body.get("channel_id", runtime.default_channel)
        run_id = start_run_from_instruction(instruction, config_path, slack_channel=channel, slack_client=slack_client)
        respond(f"Started run `{run_id}` for: {instruction}")

    # Action handlers for approval buttons
    @app.action("approve_plan")
    def handle_approve(ack, body, say):
        ack()
        run_id = body["actions"][0]["value"]
        msg_ts = body["message"]["ts"]
        approval_key = f"{run_id}_{msg_ts}"
        _approval_responses[approval_key] = "approved"
        user = body["user"]["name"]
        say(f"Plan approved by @{user} for run `{run_id}`")

    @app.action("reject_plan")
    def handle_reject(ack, body, say):
        ack()
        run_id = body["actions"][0]["value"]
        msg_ts = body["message"]["ts"]
        approval_key = f"{run_id}_{msg_ts}"
        _approval_responses[approval_key] = "rejected"
        user = body["user"]["name"]
        say(f"Plan rejected by @{user} for run `{run_id}`")

    @app.action("modify_plan")
    def handle_modify(ack, body, say):
        ack()
        run_id = body["actions"][0]["value"]
        msg_ts = body["message"]["ts"]
        approval_key = f"{run_id}_{msg_ts}"
        _approval_responses[approval_key] = "modify"
        user = body["user"]["name"]
        say(f"Plan modification requested by @{user} for run `{run_id}`")

    return app, slack_client


def run_socket_mode(runtime: SlackRuntime, config_path: str):
    app, slack_client = build_app(runtime, config_path)
    SocketModeHandler(app, runtime.app_token).start()
