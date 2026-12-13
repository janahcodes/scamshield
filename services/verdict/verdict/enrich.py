"""Facts about a website that the page itself can't fake.

- registered domain: "secure.usps.com.track-help.top" -> "track-help.top"
- domain age: from RDAP, the public registration database (the modern WHOIS).
  Scam sites are usually days or weeks old.
- phishing feed: OpenPhish's free community list of live phishing URLs.
  In AWS a scheduled Lambda function saves it to S3 every hour and the
  workers read that copy (FEED_BUCKET); locally they download it directly.
All lookups have short timeouts and fail soft: a missing fact lowers
confidence but never blocks a verdict.
"""
from __future__ import annotations

import datetime as dt
import os
import threading
import time
import urllib.request
import json

import tldextract

from scamshield_common import obs

RDAP_URL = os.environ.get("RDAP_URL", "https://rdap.org/domain/{domain}")
FEED_URL = os.environ.get("FEED_URL", "https://openphish.com/feed.txt")
FEED_BUCKET = os.environ.get("FEED_BUCKET", "")
FEED_KEY = os.environ.get("FEED_KEY", "feeds/openphish.txt")
FEED_REFRESH_S = 3600
TIMEOUT_S = 5

# Offline: use the public-suffix list bundled with tldextract (no download at startup).
_extract = tldextract.TLDExtract(suffix_list_urls=())

_age_cache: dict[str, int | None] = {}
_feed: set[str] = set()
_feed_hosts: set[str] = set()
_feed_loaded_at = 0.0
_feed_lock = threading.Lock()


def registered_domain(host: str) -> str:
    if not host:
        return ""
    ext = _extract(host)
    if not ext.suffix:  # an IP address or an internal name
        return host
    return f"{ext.domain}.{ext.suffix}" if ext.domain else host


def is_ip(host: str) -> bool:
    import ipaddress
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


def domain_age_days(domain: str) -> int | None:
    """Days since the domain was registered, or None if unknown."""
    if not domain or is_ip(domain) or "." not in domain:
        return None
    if domain in _age_cache:
        return _age_cache[domain]
    age = None
    try:
        req = urllib.request.Request(RDAP_URL.format(domain=domain), headers={"Accept": "application/rdap+json"})
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            data = json.load(r)
        for event in data.get("events", []):
            if event.get("eventAction") == "registration":
                when = dt.datetime.fromisoformat(event["eventDate"].replace("Z", "+00:00"))
                age = max(0, (dt.datetime.now(dt.timezone.utc) - when).days)
                break
    except Exception as e:  # noqa: BLE001 - any failure just means "unknown"
        obs.log("rdap_failed", level="warning", domain=domain, error=repr(e)[:150])
    _age_cache[domain] = age
    return age


def feed_match(urls: list[str], hosts: list[str]) -> bool:
    _refresh_feed()
    if any(u.rstrip("/") in _feed for u in urls if u):
        return True
    return any(h in _feed_hosts for h in hosts if h)


def _download_feed() -> bytes:
    if FEED_BUCKET:
        from scamshield_common import cloud
        found = cloud.blobs(FEED_BUCKET).get(FEED_KEY)
        if found is None:
            raise FileNotFoundError(f"{FEED_KEY} not written yet")
        return found[0]
    with urllib.request.urlopen(FEED_URL, timeout=10) as r:
        return r.read()


def _refresh_feed() -> None:
    global _feed, _feed_hosts, _feed_loaded_at
    if not (FEED_URL or FEED_BUCKET) or time.time() - _feed_loaded_at < FEED_REFRESH_S:
        return
    with _feed_lock:
        if time.time() - _feed_loaded_at < FEED_REFRESH_S:
            return
        _feed_loaded_at = time.time()  # also after a failure: retry in an hour, not per message
        try:
            lines = _download_feed().decode("utf-8", "replace").split()
            from urllib.parse import urlsplit
            _feed = {line.strip().rstrip("/") for line in lines if line.startswith("http")}
            # Only whole hosts that exist just for phishing; a URL on a shared
            # host (sites.google.com/...) must not mark the whole host.
            counts: dict[str, int] = {}
            for u in _feed:
                h = (urlsplit(u).hostname or "").lower()
                counts[h] = counts.get(h, 0) + 1
            _feed_hosts = {h for h, n in counts.items() if n >= 1 and registered_domain(h) == h}
            obs.log("feed_loaded", urls=len(_feed), hosts=len(_feed_hosts))
        except Exception as e:  # noqa: BLE001
            obs.log("feed_failed", level="warning", error=repr(e)[:150])
