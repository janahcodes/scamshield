"""The "what we've seen this week" summary behind the trends page.

Computed by the scheduled job (AWS Lambda or an Azure Container Apps job)
every few minutes and stored as one record, so a page view is a single key lookup instead of a query over
up to 1,000 checks. The API computes it directly when no recent summary
exists (local development, or before the first scheduled run).
"""
from __future__ import annotations

import collections
import time

from .urls import host_of

SUMMARY_ID = "summary#insights"
MAX_ITEMS = 1000


def compute(store, keep_days: int = 7) -> dict:
    """store: a scamshield_common.cloud store."""
    items = store.recent_checks(since=time.time() - keep_days * 86400, limit=MAX_ITEMS)
    done = [i for i in items if i.get("status") == "done" and i.get("source") != "loadtest"]
    levels = collections.Counter((i.get("verdict") or {}).get("level", "unknown") for i in done)
    brands, domains, tlds, sources = collections.Counter(), collections.Counter(), collections.Counter(), collections.Counter()
    days: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for i in done:
        level = (i.get("verdict") or {}).get("level", "unknown")
        ev = i.get("evidence") or {}
        day = time.strftime("%Y-%m-%d", time.gmtime(float(i.get("created_at", 0))))
        days[day][level] += 1
        sources[i.get("source", "web")] += 1
        if level in ("dangerous", "suspicious"):
            if ev.get("brand"):
                brands[ev["brand"]] += 1
            dom = ev.get("final_domain") or host_of(i.get("url"))
            if dom:
                domains[dom] += 1
                end = dom.rsplit(".", 1)[-1]
                if "." in dom and not end.isdigit():  # skip IP addresses and local names
                    tlds["." + end] += 1
    return {
        "total": len(done),
        "levels": dict(levels),
        "sources": dict(sources),
        "brands": brands.most_common(8),
        "domains": domains.most_common(8),
        "tlds": tlds.most_common(6),
        "days": [{"day": d, **days[d]} for d in sorted(days)][-7:],
        "median_seconds": _median([float((i.get("timings") or {}).get("total_s") or 0) for i in done if i.get("timings")]),
        "computed_at": int(time.time()),
    }


def save(store, data: dict) -> None:
    store.put({"id": SUMMARY_ID, "data": data, "updated_at": data["computed_at"]})


def load(store, max_age_s: int) -> dict | None:
    """The stored summary, if the scheduled job wrote one recently."""
    item = store.get(SUMMARY_ID)
    if not item:
        return None
    if time.time() - float(item.get("updated_at", 0)) > max_age_s:
        return None
    return item["data"]


def _median(xs: list[float]) -> float | None:
    xs = sorted(x for x in xs if x > 0)
    return round(xs[len(xs) // 2], 1) if xs else None
