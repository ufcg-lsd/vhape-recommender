from datetime import datetime, timezone

import run_experiment as r

START = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)


def test_trace_duration_is_the_last_timestamp():
    assert r.trace_duration_s({"emulation": [{"timestamp": 60}, {"timestamp": 3600}]}) == 3600


def test_progress_gives_elapsed_and_total_minutes():
    assert r.progress(1200, 3600, START).startswith("emulation at 20 of 60 min (33%)")


def test_progress_gives_the_end_time():
    assert r.progress(0, 5400, START).endswith("ends around 11:30 UTC")
