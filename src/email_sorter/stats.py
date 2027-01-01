"""Numbers about the mailbox, for the control panel. Everything comes from the app's own memory, without asking Gmail or an AI."""

from __future__ import annotations

import time
from collections import Counter, defaultdict
from statistics import mean, median

from . import state as st
from .config import Config
from .state import State

WEEKS = 26
WEEK = 7 * 86400
LEAST = 5  # a sender with fewer emails than this says little about habits
MOST = 10  # rows in each list


def statistics(state: State, config: Config, now: float | None = None) -> dict:
    now = now or time.time()
    own = config.email.lower()
    mail = [row for row in state.db.execute("SELECT * FROM history ORDER BY at") if row["sender"] != own]
    return {
        "since": mail[0]["at"] if mail else None,
        "counted_at": float(state.get_meta("history_at") or 0) or None,
        "received": len(mail),
        "per_day": round(len(mail) / max((now - mail[0]["at"]) / 86400, 1), 1) if mail else 0,
        "opened": sum(row["seen"] for row in mail),
        "weeks": _weeks(mail, now),
        "hours": _hours(mail),
        "weekdays": _weekdays(mail),
        **_senders(state, mail),
        "opening": _opening(state, own, {row["sender"]: row["name"] for row in mail}),
        "sorted": _sorted(state, config),
        "unsubscribed": _unsubscribed(state, config.unsubscribe.window_days / 30),
    }


def _weeks(mail: list, now: float) -> list[dict]:
    """The last half year in weeks of seven days that end today, oldest first. Starts where the count starts."""
    if not mail:
        return []
    count = min(WEEKS, int((now - mail[0]["at"]) // WEEK) + 1)
    weeks = [{"from": now - (count - i) * WEEK, "received": 0, "opened": 0} for i in range(count)]
    for row in mail:
        index = count - 1 - int((now - row["at"]) // WEEK)
        if 0 <= index < count:
            weeks[index]["received"] += 1
            weeks[index]["opened"] += row["seen"]
    return weeks


def _hours(mail: list) -> list[int]:
    counts = Counter(time.localtime(row["at"]).tm_hour for row in mail)
    return [counts[hour] for hour in range(24)]


def _weekdays(mail: list) -> list[int]:
    counts = Counter(time.localtime(row["at"]).tm_wday for row in mail)
    return [counts[day] for day in range(7)]  # Monday first


def _senders(state: State, mail: list) -> dict:
    grouped: dict[str, dict] = {}
    for row in mail:
        sender = grouped.setdefault(row["sender"], {"address": row["sender"], "received": 0, "opened": 0})
        sender["name"] = row["name"] or row["sender"]
        sender["received"] += 1
        sender["opened"] += row["seen"]
    senders = sorted(grouped.values(), key=lambda s: -s["received"])
    ignored = sorted(
        (s for s in senders if s["received"] >= LEAST and s["opened"] / s["received"] <= 0.1),
        key=lambda s: s["opened"] - s["received"],
    )
    for sender in ignored[:MOST]:
        known = state.sender(sender["address"])
        sender["status"] = known["status"] if known else ""
    return {"senders": len(senders), "top": senders[:MOST], "ignored": ignored[:MOST], "ignored_count": len(ignored)}


def _opening(state: State, own: str, names: dict[str, str]) -> dict:
    """How long emails wait to be opened. Only mail that arrived since the app began to look, or quick ones would be missing."""
    since = float(state.get_meta("opens_since") or 0)
    rows = state.db.execute(
        "SELECT sender, opened - arrived AS wait FROM opens WHERE timed = 1 AND arrived >= ? AND sender != ?", (since, own)
    ).fetchall()
    waits = [max(row["wait"], 0) for row in rows]
    by_sender = defaultdict(list)
    for row in rows:
        by_sender[row["sender"]].append(max(row["wait"], 0))
    ranked = sorted(
        ({"address": a, "name": names.get(a) or a, "typical": median(w), "count": len(w)} for a, w in by_sender.items() if len(w) >= 2),
        key=lambda s: s["typical"],
    )
    return {
        "since": since or None,
        "count": len(waits),
        "typical": median(waits) if waits else None,
        "average": mean(waits) if waits else None,
        "waiting": state.db.execute("SELECT count(*) FROM opens WHERE opened IS NULL AND sender != ?", (own,)).fetchone()[0],
        "fastest": ranked[:5],
    }


def _sorted(state: State, config: Config) -> dict:
    def count(column: str, names) -> list[dict]:
        found = dict(state.db.execute(f"SELECT {column}, count(*) FROM sorted GROUP BY {column}").fetchall())
        return [{"name": name, "count": found.get(name, 0)} for name in names]

    return {
        "total": state.db.execute("SELECT count(*) FROM sorted").fetchone()[0],
        "corrected": state.db.execute("SELECT count(*) FROM corrections").fetchone()[0],
        "types": sorted(count("type", config.categories.types), key=lambda t: -t["count"]),
        "importance": count("importance", config.categories.importance),
        "tokens": state.usage(30)[1],
    }


def _unsubscribed(state: State, months: float) -> dict:
    """What no longer arrives: what those senders used to send, per month."""
    rows = state.senders(st.UNSUBSCRIBED)
    return {"senders": len(rows), "per_month": round(sum(row["received"] or 0 for row in rows) / max(months, 1))}
