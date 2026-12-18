"""Delivery statistics: event log and the /stats report."""

import datetime
import time
from urllib.parse import urlparse

from formatting import _fmt_bytes, _fmt_eta
from settings import stats_report_interval
from storage import db_query
from strings import t


def log_event(
    user_id: int | None,
    mode: str,
    url: str,
    kind: str = "video",
    bytes_: int = 0,
    duration: float = 0.0,
    route: str = "direct",
    ok: bool = True,
    error: str = "",
    chat_id: int | None = None,
    transcoded: bool = False,
) -> None:
    """Record one delivery attempt for the /stats report. Never raises."""
    try:
        domain = (urlparse(url).netloc or "").lower().removeprefix("www.")
        db_query(
            "INSERT INTO stats_events (ts, user_id, chat_id, mode, url, domain, kind, bytes, duration, route, ok, error, transcoded) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                time.time(),
                user_id,
                chat_id,
                mode,
                (url or "")[:300],
                domain[:100],
                kind,
                int(bytes_ or 0),
                float(duration or 0),
                (route or "direct")[:20],
                1 if ok else 0,
                (error or "")[:300],
                1 if transcoded else 0,
            ),
            commit=True,
        )
    except Exception:
        pass


def _stats_rows(cutoff: float) -> list[tuple]:
    return db_query(
        "SELECT ts, user_id, mode, domain, kind, bytes, duration, route, ok, error, transcoded "
        "FROM stats_events WHERE ts >= ?",
        (cutoff,),
    )


def _build_stats_report(period: str, user_id: int | None = None) -> str:
    """Render the /stats report body for `period` ('1d'/'7d'/'30d'/'all').

    `user_id` narrows the report to one person.
    """
    periods = {"1d": 86400, "7d": 604800, "30d": 2592000, "all": 10**12}
    seconds = periods.get(period, 604800)
    now = time.time()
    rows = _stats_rows(now - seconds)
    if user_id is not None:
        rows = [r for r in rows if r[1] == user_id]

    total = len(rows)
    ok = sum(1 for r in rows if r[8])
    cache_hits = sum(1 for r in rows if (r[7] or "") == "cache")
    total_bytes = sum(r[5] or 0 for r in rows)
    transcodes = sum(1 for r in rows if r[10])
    durations = [r[6] for r in rows if r[8] and r[6]]
    avg_dur = sum(durations) / len(durations) if durations else 0

    # all-time summary, independent of the report period
    all_row = db_query(
        "SELECT COUNT(*), COUNT(DISTINCT user_id), COALESCE(SUM(bytes), 0), "
        "COALESCE(SUM(transcoded), 0) FROM stats_events"
    )[0]
    alltime_line = t(
        "stats_alltime",
        total=all_row[0],
        users=all_row[1],
        size=_fmt_bytes(all_row[2]),
        trans=all_row[3],
    )

    # unique users over fixed windows (independent of the report period)
    def uniq(window: float) -> int:
        return len(
            {
                r[0]
                for r in db_query(
                    "SELECT user_id FROM stats_events WHERE ts >= ?",
                    (now - window,),
                )
                if r[0] is not None
            }
        )

    users_line = t(
        "stats_users",
        d1=uniq(86400),
        d7=uniq(604800),
        d30=uniq(2592000),
        all=uniq(10**12),
    )

    def top(key_idx: int, value_idx: int | None = None, limit: int = 8):
        counts: dict = {}
        for r in rows:
            k = r[key_idx] or t("stats_none")
            if value_idx is None:
                counts[k] = counts.get(k, 0) + 1
            else:
                counts[k] = counts.get(k, 0) + (r[value_idx] or 0)
        return sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:limit]

    domains = top(3)
    routes = top(7)
    modes = top(2, limit=4)  # pm / guest / inline / cache mix
    by_req = top(1, limit=5)
    by_bytes = top(1, value_idx=5, limit=5)
    err_counts: dict = {}
    for r in rows:
        if not r[8] and r[9]:
            err_counts[r[9]] = err_counts.get(r[9], 0) + 1
    errors = sorted(err_counts.items(), key=lambda kv: kv[1], reverse=True)[:5]

    def fmt_list(items, fmt):
        return "\n".join(fmt(k, v) for k, v in items) or t("stats_none")

    # per-day activity (last 7 days within the period)
    days: dict[float, int] = {}
    day_floor = now - min(seconds, 7 * 86400)
    for r in rows:
        if r[0] >= day_floor:
            day_ts = datetime.datetime.fromtimestamp(r[0]).replace(
                hour=0, minute=0, second=0, microsecond=0
            ).timestamp()
            days[day_ts] = days.get(day_ts, 0) + 1
    days_line = " · ".join(
        f"{datetime.datetime.fromtimestamp(ts):%d.%m}: {c}"
        for ts, c in sorted(days.items())
    ) or t("stats_none")

    names: dict[int, str] = {}
    for uid in {k for k, _ in by_req} | {k for k, _ in by_bytes}:
        if isinstance(uid, int):
            row = db_query(
                "SELECT username, first_name FROM access_users WHERE user_id = ?",
                (uid,),
                fetchone=True,
            )
            names[uid] = (
                f"@{row[0]}" if row and row[0] else (row[1] if row else str(uid))
            )

    def user_fmt(k, v):
        label = names.get(k, str(k)) if isinstance(k, int) else str(k)
        return f"• {label} — {v}"

    def bytes_fmt(k, v):
        label = names.get(k, str(k)) if isinstance(k, int) else str(k)
        return f"• {label} — {_fmt_bytes(v)}"

    title = t("stats_title", period=period)
    if user_id is not None:
        row = db_query(
            "SELECT username, first_name FROM access_users WHERE user_id = ?",
            (user_id,),
            fetchone=True,
        )
        who = (
            f"@{row[0]}"
            if row and row[0]
            else (row[1] if row else str(user_id))
        )
        title = f"{title} — {who}"

    text = "\n\n".join(
        [
            title
            + "\n"
            + t(
                "stats_totals",
                total=total,
                ok=ok,
                err=total - ok,
                cache=cache_hits,
            )
            + "\n"
            + users_line
            + "\n"
            + t(
                "stats_traffic",
                size=_fmt_bytes(total_bytes),
                avg=_fmt_eta(avg_dur),
            )
            + "\n"
            + t("stats_transcodes", n=transcodes)
            + "\n"
            + alltime_line,
            t("stats_modes")
            + "\n"
            + fmt_list(modes, lambda k, v: f"• {k} — {v}"),
            t("stats_days") + "\n" + days_line,
            t("stats_domains")
            + "\n"
            + fmt_list(domains, lambda k, v: f"• {k} — {v}"),
            t("stats_routes")
            + "\n"
            + fmt_list(routes, lambda k, v: f"• {k} — {v}"),
            t("stats_top_users") + "\n" + fmt_list(by_req, user_fmt),
            t("stats_top_bytes") + "\n" + fmt_list(by_bytes, bytes_fmt),
            t("stats_errors")
            + "\n"
            + fmt_list(errors, lambda k, v: f"• {str(k)[:80]} ×{v}"),
        ]
    )
    return text[:4000]


STATS_REPORT_PERIODS = {"1d": 86400, "7d": 604800, "30d": 2592000}


def _report_interval() -> str:
    """Effective auto-report period: bot setting (bot_kv) over config default."""
    try:
        row = db_query(
            "SELECT value FROM bot_kv WHERE key = 'stats_report_interval'",
            fetchone=True,
        )
        if row and row[0]:
            return row[0]
    except Exception:
        pass
    return (stats_report_interval or "off").lower()

