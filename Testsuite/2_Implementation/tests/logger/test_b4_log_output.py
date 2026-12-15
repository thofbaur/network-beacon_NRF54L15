"""B4 - dsa_logger.LogOutput writes the line format that downstream
processing parses, format v2 (S5):
'<YYYY-mm-ddTHH:MM:SS.mmm+hh:mm>,ID: <id>,<decoded line>' (local time with
milliseconds and its UTC offset).
See 1_Specification/B_logger.md.
"""

from __future__ import annotations

import re
from datetime import datetime as real_datetime
from datetime import timezone

import pytest

import frames
from repo import dsa_logger

LINE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}[+-]\d{2}:\d{2},ID: (\d{1,3}),(.+)$")


@pytest.fixture(scope="module")
def log():
    return dsa_logger()


def write_transfer(log, out):
    parser = log.MessageParser()
    for message in parser.feed(
        frames.raw_frame(48, frames.time_contacts_voltage(10, 1, 3000))
        + frames.raw_frame(48, frames.data([(5, 9, 70)]))
        + frames.raw_frame(48, frames.finished())
    ):
        out.write_message(message)


def test_b4_file_name_pattern(log, tmp_path):
    out = log.LogOutput(tmp_path)
    assert re.fullmatch(r"dsa_\d{8}_\d{4}\.log", out.path.name)
    assert out.path.parent == tmp_path


def test_b4_line_format(log, tmp_path):
    out = log.LogOutput(tmp_path)
    out.open()
    write_transfer(log, out)
    out.close()
    text = out.path.read_text(encoding="utf-8")
    rows = text.splitlines()
    assert len(rows) == 5
    for row in rows:
        m = LINE_RE.match(row)
        assert m, f"unexpected log line format: {row!r}"
        assert m.group(1) == "48"
    assert rows[0].endswith(",ID: 48,Current Timer: 10")
    assert rows[3].endswith(",ID: 48,ID2: 5, Timer: 9, RSSI: -70")
    assert rows[4].endswith(",ID: 48,Transfer complete. Disconnecting")
    assert "\r" not in text, "log lines must use LF line endings on every OS"


def test_b4_appends_to_existing_file(log, tmp_path):
    first = log.LogOutput(tmp_path)
    first.open()
    write_transfer(log, first)
    first.close()
    second = log.LogOutput(tmp_path)
    second.path = first.path
    second.open()
    write_transfer(log, second)
    second.close()
    assert len(first.path.read_text(encoding="utf-8").splitlines()) == 10


def test_b4_lines_are_flushed_per_message(log, tmp_path):
    out = log.LogOutput(tmp_path)
    out.open()
    write_transfer(log, out)
    # Not closed yet: content must already be on disk (crash safety).
    assert len(out.path.read_text(encoding="utf-8").splitlines()) == 5
    out.close()


def test_b4_missing_output_folder_is_created(log, tmp_path):
    out = log.LogOutput(tmp_path / "new" / "day")
    out.open()
    write_transfer(log, out)
    out.close()
    assert len(out.path.read_text(encoding="utf-8").splitlines()) == 5


def test_b4_write_without_open_raises(log, tmp_path):
    out = log.LogOutput(tmp_path)
    msg = next(iter(log.MessageParser().feed(frames.raw_frame(1, frames.connect_status(0)))))
    with pytest.raises(RuntimeError):
        out.write_message(msg)


def local_prefix(epoch_s: float) -> str:
    """Expected stamp in the machine's zone, without relying on the code
    under test: local time, milliseconds, offset +hh:mm."""
    d = real_datetime.fromtimestamp(epoch_s, tz=timezone.utc).astimezone()
    off = int(d.utcoffset().total_seconds()) // 60
    sign = "+" if off >= 0 else "-"
    return (d.strftime("%Y-%m-%dT%H:%M:%S") + f".{d.microsecond // 1000:03d}"
            + f"{sign}{abs(off) // 60:02d}:{abs(off) % 60:02d}")


def test_b4_timestamp_is_wall_clock(log, tmp_path, monkeypatch):
    class FixedDatetime(real_datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 8, 15, 22, 0, 1)

    monkeypatch.setattr(log, "datetime", FixedDatetime)
    epoch = real_datetime(2026, 8, 15, 22, 0, 1, 250_000).timestamp()
    out = log.LogOutput(tmp_path, clock=lambda: epoch)
    out.open()
    write_transfer(log, out)
    out.close()
    assert out.path.name == "dsa_20260815_2200.log"
    text = out.path.read_text(encoding="utf-8")
    assert text.startswith(local_prefix(epoch) + ",ID: 48,")
    assert text.startswith("2026-08-15T22:00:01.250")


def test_b4_timestamp_round_trips_through_the_summer_time_end(log):
    """S5: the stamp names the instant unambiguously, also in the repeated
    hour at the end of summer time (Europe: 2026-10-25 01:00 UTC): parsed
    back it gives the same instant to the millisecond."""
    end = real_datetime(2026, 10, 25, 1, 0, tzinfo=timezone.utc).timestamp()
    for epoch in (end - 1800.123, end - 0.001, end, end + 1800.5, end + 3599.999):
        stamp = log.format_timestamp(epoch)
        assert stamp == local_prefix(epoch)
        assert abs(real_datetime.fromisoformat(stamp).timestamp() - epoch) < 0.001
    first, second = log.format_timestamp(end - 1800), log.format_timestamp(end + 1800)
    assert first != second


def test_b4_arrival_time_is_written_not_the_write_time(log, tmp_path):
    """S5: a message carrying its arrival time is stamped with it, however
    late it is written."""
    arrival = real_datetime(2026, 11, 17, 14, 3, 25, 123_000).timestamp()
    out = log.LogOutput(tmp_path, clock=lambda: arrival + 5.0)
    out.open()
    message = next(iter(log.MessageParser().feed(frames.raw_frame(48, frames.connect_status(0)), arrival)))
    assert message.received_at == arrival
    out.write_message(message)
    out.close()
    assert out.path.read_text(encoding="utf-8") == local_prefix(arrival) + ",ID: 48,Status: 0\n"


# --- Q3: daily files (the station) ------------------------------------------------

def local_epoch(*fields):
    return real_datetime(*fields).timestamp()


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def message(log, beacon, line, at):
    return log.ParsedMessage(beacon, 0, "TEST", b"", (line,), at)


def test_b4_daily_switch_at_local_midnight(log, tmp_path):
    """Q3: with `daily`, the first message after local midnight goes into a
    new file named after the switch; the hooks write the end of the old and
    the head of the new file; no message is lost or doubled."""
    clock = Clock(local_epoch(2026, 12, 15, 23, 59, 30))
    out = log.LogOutput(tmp_path, clock=clock, daily=True)
    events = []
    out.opened = lambda prev: (events.append(("opened", prev and prev.name)),
                               out.write_message(message(log, "Station", "head", clock())))
    out.closing = lambda nxt: (events.append(("closing", nxt.name)),
                               out.write_message(message(log, "Station", f"to {nxt.name}", clock())))
    out.open()
    first = out.path
    out.write_message(message(log, "7", "before", clock()))
    out.sync()
    clock.t = local_epoch(2026, 12, 15, 23, 59, 59)
    out.write_message(message(log, "7", "same day", clock()))
    clock.t = local_epoch(2026, 12, 16, 0, 0, 20)
    out.write_message(message(log, "7", "after", local_epoch(2026, 12, 15, 23, 59, 59) + 0.9))
    out.sync()
    out.close()
    assert first.name == "dsa_20261215_2359.log" and out.path.name == "dsa_20261216_0000.log"
    assert events == [("opened", None), ("closing", "dsa_20261216_0000.log"), ("opened", "dsa_20261215_2359.log")]
    old = [line.split(",", 2)[2] for line in first.read_text(encoding="utf-8").splitlines()]
    new = [line.split(",", 2)[2] for line in out.path.read_text(encoding="utf-8").splitlines()]
    assert old == ["head", "before", "same day", "to dsa_20261216_0000.log"]
    assert new == ["head", "after"]
    assert new and out.path.read_text(encoding="utf-8").splitlines()[1].startswith("2026-12-15T23:59:59.900"), \
        "the line keeps its arrival time"


def test_b4_daily_sync_covers_the_new_file(log, tmp_path, monkeypatch):
    """Q3: the switch happens inside write_message, so the caller's sync
    after it (the station's ack follows it) syncs the new file."""
    clock = Clock(local_epoch(2026, 12, 15, 23, 59, 0))
    out = log.LogOutput(tmp_path, clock=clock, daily=True)
    out.open()
    synced = []
    real_fsync = log.os.fsync
    monkeypatch.setattr(log.os, "fsync", lambda fd: synced.append(fd) or real_fsync(fd))
    clock.t = local_epoch(2026, 12, 16, 0, 1, 0)
    out.write_message(message(log, "7", "batch", clock()))
    fd_new = out._file.fileno()
    out.sync()
    out.close()
    assert synced[-1] == fd_new and len(synced) == 2, "old file synced at the switch, new file by the caller"


def test_b4_without_daily_no_switch(log, tmp_path):
    """The UART logger (no `daily`) keeps one file across midnight."""
    clock = Clock(local_epoch(2026, 12, 15, 23, 59, 0))
    out = log.LogOutput(tmp_path, clock=clock)
    out.open()
    clock.t = local_epoch(2026, 12, 16, 0, 1, 0)
    out.write_message(message(log, "7", "after", clock()))
    out.close()
    assert [p.name for p in tmp_path.iterdir()] == ["dsa_20261215_2359.log"]
    assert log.LOG_FORMAT_VERSION == 2
