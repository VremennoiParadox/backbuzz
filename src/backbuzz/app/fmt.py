"""Small text helpers for the window."""

from __future__ import annotations

from datetime import datetime

STATE_LABELS = {
    "stopped": "Stopped",
    "starting": "Starting…",
    "running": "Running",
    "paused": "Paused while you play",
    "recovering": "Restarting…",
    "error": "Stopped after an error",
    "stopping": "Stopping…",
}


def duration(seconds: float) -> str:
    s = int(max(seconds, 0))
    h, rem = divmod(s, 3600)
    m = rem // 60
    if h:
        return f"{h}h {m:02d}m"
    if m:
        return f"{m}m"
    return f"{s}s"


def when(ts: float, now: datetime | None = None) -> str:
    now = now or datetime.now()
    t = datetime.fromtimestamp(ts)
    hhmm = t.strftime("%H:%M")
    days = (t.date() - now.date()).days
    if days == 0:
        return hhmm
    if days == 1:
        return f"tomorrow {hhmm}"
    if days == -1:
        return f"yesterday {hhmm}"
    return t.strftime("%a ") + hhmm


def when_phrase(ts: float, now: datetime | None = None) -> str:
    """'at 07:00', 'tomorrow at 07:00', 'Fri at 23:00'."""
    now = now or datetime.now()
    t = datetime.fromtimestamp(ts)
    days = (t.date() - now.date()).days
    day = {0: "", 1: "tomorrow ", -1: "yesterday "}.get(days, t.strftime("%a "))
    return f"{day}at {t:%H:%M}"


def status_line(st: dict) -> str:
    parts: list[str] = []
    if st.get("state") == "running" and st.get("since"):
        parts.append("Running since " + when(st["since"]))
    nxt = st.get("next_change")
    if nxt:
        verb = "Schedule stops" if nxt["kind"] == "stop" else "Scheduled to start"
        parts.append(f"{verb} {when_phrase(nxt['at'])}")
    n = st.get("restarts_today", 0)
    if n:
        parts.append(f"{n} restart{'s' if n != 1 else ''} today")
    if st.get("state") == "error" and st.get("error"):
        return st["error"]
    return " · ".join(parts)
