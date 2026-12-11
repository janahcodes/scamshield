"""Finding links in a pasted message, and removing personal details from it.

Scam texts rarely contain a clean "https://..." link. They write
"usps-redelivery.top/track" or "www.amaz0n-help.com", so a bare domain with a
common top-level domain counts as a link too.
"""
from __future__ import annotations

import hashlib
import re
from urllib.parse import urlsplit, urlunsplit

# Top-level domains we accept for links written without http:// or www.
# (With http:// or www. any TLD is accepted.)
_BARE_TLDS = (
    "com|net|org|info|biz|us|co|io|me|ly|app|site|online|link|click|top|xyz|icu|live|"
    "cfd|sbs|shop|store|vip|buzz|rest|support|help|services|delivery|lol|cc|tk|ml|ga|"
    "cf|gq|club|win|loan|bond|today|world|website|space|fun|pro|uk|ca|au|de|fr|in"
)

_URL = re.compile(
    r"(?i)\b("
    r"(?:https?://|www\.)[^\s<>\"'`]+"                       # explicit links
    r"|(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:" + _BARE_TLDS + r")"
    r"(?::\d{2,5})?(?:/[^\s<>\"'`]*)?"                       # bare domains
    r")"
)
_TRAILING = ".,;:!?)]}'\"…"

_PHONE = re.compile(r"(?<!\w)(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}(?!\w)")
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_LONG_NUMBER = re.compile(r"\b(?:\d[ -]?){8,19}\b")  # card / account numbers


def extract_urls(text: str, limit: int = 3) -> list[str]:
    """Return up to `limit` distinct, normalized URLs found in the text, in order."""
    found: list[str] = []
    for m in _URL.finditer(text or ""):
        raw = m.group(1).rstrip(_TRAILING)
        start = m.start(1)
        if (start > 0 and text[start - 1] in "@.") or "@" in raw.split("/")[0]:
            continue  # the domain part of an email address, not a link
        url = normalize_url(raw)
        if url and url not in found:
            found.append(url)
        if len(found) >= limit:
            break
    return found


def normalize_url(raw: str) -> str | None:
    """Add a scheme if missing, lowercase the host, drop the #fragment."""
    raw = raw.strip()
    if not raw:
        return None
    if not re.match(r"(?i)^[a-z][a-z0-9+.-]*://", raw):
        raw = "http://" + raw  # what a phone does when you tap a bare link
    try:
        parts = urlsplit(raw)
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None
    netloc = parts.hostname.lower()
    if parts.port:
        netloc += f":{parts.port}"
    return urlunsplit((parts.scheme.lower(), netloc, parts.path or "/", parts.query, ""))


def url_hash(url: str) -> str:
    """Stable key for the 24-hour result cache."""
    return hashlib.sha256(url.encode()).hexdigest()[:32]


def host_of(url: str | None) -> str:
    try:
        return (urlsplit(url or "").hostname or "").lower()
    except ValueError:
        return ""


def redact(text: str) -> str:
    """Replace phone numbers, email addresses and long numbers before storing a message."""
    text = _EMAIL.sub("[email]", text or "")
    text = _LONG_NUMBER.sub("[number]", text)
    return _PHONE.sub("[phone]", text)
