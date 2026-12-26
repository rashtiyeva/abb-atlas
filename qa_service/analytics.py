from datetime import UTC, datetime, timedelta
from math import ceil
from statistics import mean, median
from typing import Literal

from qa_service import storage

Period = Literal["today", "7d", "all"]
RESOLVED_STATUSES = {
    "answered",
    "insufficient_evidence",
    "needs_clarification",
    "out_of_scope",
}
ROUTES = ("rag", "web", "hybrid")


def _bucket_start(stamp: datetime, unit: str) -> datetime:
    stamp = stamp.replace(minute=0, second=0, microsecond=0)
    if unit != "hour":
        stamp = stamp.replace(hour=0)
    if unit in ("month", "year"):
        stamp = stamp.replace(day=1)
    if unit == "year":
        stamp = stamp.replace(month=1)
    return stamp


def _next_bucket(stamp: datetime, unit: str) -> datetime:
    if unit == "hour":
        return stamp + timedelta(hours=1)
    if unit == "day":
        return stamp + timedelta(days=1)
    if unit == "year" or stamp.month == 12:
        return stamp.replace(year=stamp.year + 1, month=1)
    return stamp.replace(month=stamp.month + 1)


def summarize(period: Period, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    start = {"today": today, "7d": today - timedelta(days=6), "all": None}[period]
    rows = storage.analytics_rows(start, now)
    unit = "hour" if period == "today" else "day"
    if period == "all" and rows:
        start = datetime.fromisoformat(rows[0][0])
        days = (today - start).days
        if days >= 730:
            unit = "year"
        elif days >= 31:
            unit = "month"

    buckets = {}
    if start is not None:
        cursor = _bucket_start(start, unit)
        while cursor <= now:
            buckets[cursor.isoformat()] = (dict.fromkeys(ROUTES, 0), [])
            cursor = _next_bucket(cursor, unit)

    successful = 0
    latencies = []
    route_totals = dict.fromkeys(ROUTES, 0)
    for received_at, status, source, total_ms in rows:
        if status not in RESOLVED_STATUSES:
            continue
        successful += 1
        latencies.append(total_ms)
        key = _bucket_start(datetime.fromisoformat(received_at), unit).isoformat()
        counts, times = buckets[key]
        times.append(total_ms)
        if status == "answered" and source in route_totals:
            counts[source] += 1
            route_totals[source] += 1

    series = []
    for stamp, (counts, times) in buckets.items():
        times.sort()
        series.append(
            {
                "start": stamp,
                **counts,
                "p50_ms": median(times) if times else None,
                "p95_ms": times[ceil(0.95 * len(times)) - 1] if times else None,
            }
        )

    return {
        "period": period,
        "bucket": unit,
        "total_requests": len(rows),
        "successful_requests": successful,
        "routes": route_totals,
        "average_latency_ms": mean(latencies) if latencies else None,
        "series": series,
    }
