"""Weekly macro schedule: a daily time window on chosen days.

A window may cross midnight (23:00 → 07:00). It then belongs to the day it
starts on: "Fri 23:00 → 07:00" runs Friday night into Saturday morning even if
Saturday is not selected.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time, timedelta

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def parse_hhmm(text: str) -> time:
    hh, mm = text.strip().split(":")
    return time(int(hh), int(mm))


@dataclass
class Schedule:
    enabled: bool = False
    days: list[str] = field(default_factory=lambda: list(DAYS))
    start: str = "23:00"
    end: str = "07:00"

    def _bounds(self) -> tuple[time, time]:
        return parse_hhmm(self.start), parse_hhmm(self.end)

    def _window_for(self, day: datetime) -> tuple[datetime, datetime] | None:
        """The window that starts on `day`'s date, if that day is selected."""
        if DAYS[day.weekday()] not in self.days:
            return None
        s, e = self._bounds()
        begin = datetime.combine(day.date(), s, tzinfo=day.tzinfo)
        end = datetime.combine(day.date(), e, tzinfo=day.tzinfo)
        if end <= begin:  # crosses midnight (or start == end: a full day)
            end += timedelta(days=1)
        return begin, end

    def is_active(self, now: datetime) -> bool:
        if not self.enabled or not self.days:
            return False
        for offset in (0, -1):  # today's window, or yesterday's that runs past midnight
            w = self._window_for(now + timedelta(days=offset))
            if w and w[0] <= now < w[1]:
                return True
        return False

    def next_change(self, now: datetime) -> tuple[str, datetime] | None:
        """("start" | "stop", when) for the next edge after `now`, or None."""
        if not self.enabled or not self.days:
            return None
        edges: set[datetime] = set()
        for offset in range(-1, 8):
            w = self._window_for(now + timedelta(days=offset))
            if w:
                edges.update(w)
        active = self.is_active(now)
        for when in sorted(e for e in edges if e > now):
            # an edge only counts if the state really flips there
            # (back-to-back windows end and start at the same instant)
            if self.is_active(when) != active:
                return ("stop" if active else "start"), when
        return None
