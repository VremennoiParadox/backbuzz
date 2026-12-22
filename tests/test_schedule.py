from datetime import datetime

from backbuzz.schedule import Schedule

# 2026-12-18 is a Friday
FRI = datetime(2026, 12, 18)


def at(day_offset: int, hh: int, mm: int = 0) -> datetime:
    return FRI.replace(day=18 + day_offset, hour=hh, minute=mm)


def test_disabled_is_never_active():
    s = Schedule(enabled=False)
    assert not s.is_active(at(0, 23, 30))
    assert s.next_change(at(0, 12)) is None


def test_same_day_window():
    s = Schedule(enabled=True, start="09:00", end="17:00")
    assert not s.is_active(at(0, 8, 59))
    assert s.is_active(at(0, 9, 0))
    assert s.is_active(at(0, 16, 59))
    assert not s.is_active(at(0, 17, 0))


def test_overnight_window_belongs_to_start_day():
    s = Schedule(enabled=True, days=["fri"], start="23:00", end="07:00")
    assert s.is_active(at(0, 23, 30))  # Friday night
    assert s.is_active(at(1, 6, 59))  # Saturday morning, Saturday not selected
    assert not s.is_active(at(1, 7, 0))
    assert not s.is_active(at(1, 23, 30))  # Saturday night not selected
    assert not s.is_active(at(0, 6, 0))  # Friday morning = Thursday's window


def test_next_change_start_then_stop():
    s = Schedule(enabled=True, days=["fri"], start="23:00", end="07:00")
    assert s.next_change(at(0, 12)) == ("start", at(0, 23))
    assert s.next_change(at(0, 23, 30)) == ("stop", at(1, 7))


def test_next_change_skips_unselected_days():
    s = Schedule(enabled=True, days=["mon"], start="10:00", end="11:00")
    kind, when = s.next_change(at(0, 12))
    assert kind == "start" and when.weekday() == 0  # next Monday


def test_back_to_back_windows_do_not_stop_in_between():
    s = Schedule(enabled=True, start="00:00", end="00:00")  # every day, all day
    assert s.is_active(at(0, 12))
    assert s.next_change(at(0, 12)) is None


def test_status_line_wording():
    from backbuzz.app.fmt import when_phrase
    now = datetime(2026, 12, 18, 23, 0)
    assert when_phrase(datetime(2026, 12, 19, 7, 0).timestamp(), now) == "tomorrow at 07:00"
    assert when_phrase(datetime(2026, 12, 18, 23, 30).timestamp(), now) == "at 23:30"
    assert when_phrase(datetime(2026, 12, 21, 23, 0).timestamp(), now) == "Mon at 23:00"
