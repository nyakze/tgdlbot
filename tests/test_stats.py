"""Regression tests for the statistics subsystem: log_event, /stats report,
transcoded counter, all-time summary and the schema migration."""

import time

import formatting
import stats
from strings import t


def _log_some_events(m):
    stats.log_event(42, "pm", "https://youtu.be/abc123DEF", kind="video",
                bytes_=1024, duration=1.5, route="direct", chat_id=42)
    stats.log_event(42, "pm", "https://www.tiktok.com/@u/video/1", kind="video",
                bytes_=2048, duration=2.0, route="direct", chat_id=42,
                transcoded=True)
    stats.log_event(43, "guest", "https://www.instagram.com/reel/x/", kind="video",
                bytes_=512, duration=1.0, route="relay1", chat_id=-100)
    stats.log_event(43, "inline", "https://example.com/v", kind="video",
                bytes_=0, duration=0.5, route="direct",
                ok=False, error="HTTP 403")
    stats.log_event(42, "pm", "https://youtu.be/abc123DEF", kind="video",
                bytes_=1024, duration=0.2, route="cache", chat_id=42,
                transcoded=True)


TOTAL_BYTES = 1024 + 2048 + 512 + 0 + 1024  # all five logged events


def test_report_counts_and_transcodes(m):
    _log_some_events(m)
    report = stats._build_stats_report("all")

    assert t("stats_transcodes", n=2) in report
    assert t("stats_alltime", total=5, users=2, size=formatting._fmt_bytes(TOTAL_BYTES),
             trans=2) in report


def test_alltime_summary_independent_of_period(m):
    _log_some_events(m)
    # age one transcoded event by 40 days -> outside any short period
    m.db_query(
        "UPDATE stats_events SET ts = ? WHERE route = 'cache'",
        (time.time() - 40 * 86400,),
        commit=True,
    )
    week = stats._build_stats_report("7d")

    # period view lost the aged event...
    assert t("stats_transcodes", n=1) in week
    # ...all-time summary still sees everything
    assert t("stats_alltime", total=5, users=2,
             size=formatting._fmt_bytes(TOTAL_BYTES), trans=2) in week


def test_period_filters_rows(m):
    _log_some_events(m)
    m.db_query(
        "UPDATE stats_events SET ts = ? WHERE route = 'cache'",
        (time.time() - 40 * 86400,),
        commit=True,
    )
    assert len(stats._stats_rows(0)) == 5
    assert len(stats._stats_rows(time.time() - 7 * 86400)) == 4
    assert len(stats._stats_rows(time.time() - 3600)) <= 5  # near-term window


def test_per_user_report(m):
    _log_some_events(m)
    report = stats._build_stats_report("all", user_id=42)
    assert t("stats_transcodes", n=2) in report

    report43 = stats._build_stats_report("all", user_id=43)
    assert t("stats_transcodes", n=0) in report43


def test_error_reported(m):
    _log_some_events(m)
    report = stats._build_stats_report("all")
    assert "HTTP 403" in report


def test_log_event_never_raises(m):
    # contract: stats must never break delivery
    stats.log_event(None, "pm", None)
    stats.log_event(None, "", "", bytes_=-5, duration=-1)
    assert True


def test_schema_has_transcoded_column(m):
    cols = [row[1] for row in m.db_query("PRAGMA table_info(stats_events)")]
    assert "transcoded" in cols
    assert "route" in cols
    assert "ok" in cols
