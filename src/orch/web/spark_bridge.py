"""Consolidation -> ``spark:notify`` bridge (Phase 3, Synchroverse proactive agency).

When memory consolidation runs (or on a cron tick), this picks an aged diary
entry and emits a ``spark:notify`` onto the AIRI WS bus (``:6121``). The client's
existing inbound ``spark:notify`` handler turns it into an unprompted spoken
reaction — so the character brings up an old diary entry on its own, with no new
client code for the reaction itself.

The payload-building and selection logic are pure (unit-tested); the WS send is a
thin best-effort emitter (``websockets``, imported lazily).
"""
from __future__ import annotations

import json
from typing import Any, Dict, List

DEFAULT_BUS_URL = "ws://localhost:6121/ws"
SECONDS_PER_DAY = 86_400


def build_diary_notify(entry_id: str, diary_snippet: str) -> Dict[str, Any]:
    """Construct a ``spark:notify`` bus message carrying a resurfaced diary snippet.

    The ``data`` block matches ``SparkNotifyEvent`` (plugin-protocol ``events.ts``)
    so the client's inbound handler routes it to ``sparkNotifyAgent`` and speaks it.
    """
    return {
        "type": "spark:notify",
        "source": "synchroverse:consolidation",
        "data": {
            "id": f"diary-{entry_id}",
            "eventId": entry_id,
            "kind": "ping",
            "urgency": "soon",
            "headline": "A memory resurfaced",
            "note": diary_snippet,
            "destinations": ["character"],
            "payload": {"diaryEntryId": entry_id},
        },
    }


def select_aged_diary_entries(
    entries: List[Dict[str, Any]],
    *,
    min_age_days: float,
    now_ts: float,
) -> List[Dict[str, Any]]:
    """Return diary entries older than ``min_age_days`` by ``created_at_ts`` (epoch seconds).

    Non-diary entries and entries without a numeric timestamp are skipped, so a
    recent diary or a note never resurfaces.
    """
    cutoff = now_ts - min_age_days * SECONDS_PER_DAY
    aged: List[Dict[str, Any]] = []
    for entry in entries:
        if entry.get("kind") != "diary":
            continue
        ts = entry.get("created_at_ts")
        if not isinstance(ts, (int, float)):
            continue
        if ts <= cutoff:
            aged.append(entry)
    return aged


async def _send_async(ws_url: str, message: Dict[str, Any]) -> None:
    import websockets  # lazy: only needed when actually emitting on the bus

    async with websockets.connect(ws_url) as ws:
        await ws.send(json.dumps(message))


def send_notify(message: Dict[str, Any], *, ws_url: str = DEFAULT_BUS_URL) -> None:
    """Emit one bus message over the AIRI WS bus (best-effort, blocking)."""
    import asyncio

    asyncio.run(_send_async(ws_url, message))


def run_consolidation_once(
    entries: List[Dict[str, Any]],
    *,
    now_ts: float,
    min_age_days: float = 2.0,
    ws_url: str = DEFAULT_BUS_URL,
) -> int:
    """Select aged diary entries and emit a ``spark:notify`` for each; returns the count sent."""
    aged = select_aged_diary_entries(entries, min_age_days=min_age_days, now_ts=now_ts)
    for entry in aged:
        send_notify(
            build_diary_notify(str(entry.get("id", "")), str(entry.get("text", ""))),
            ws_url=ws_url,
        )
    return len(aged)
