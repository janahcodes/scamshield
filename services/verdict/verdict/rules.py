"""Rule-based scoring: explainable signals with fixed weights.

The rules run on every check and always produce a verdict on their own. The
AI step (ai.py) only writes a clearer explanation and may RAISE the risk
level; it can never lower it below what these rules found (see merge()).
That keeps the system safe if the AI is unavailable, wrong, or manipulated
by text on the scam page.

A "hard" signal decides "dangerous" on its own (e.g. a page that claims to
be USPS, isn't on usps.com, and asks for a card number). Soft signals add
points: 2+ points is "suspicious", 5+ is "dangerous".
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from . import brands, enrich

LEVELS = ["likely_safe", "unknown", "suspicious", "dangerous"]  # increasing risk
SHORTENERS = {"bit.ly", "tinyurl.com", "t.co", "rb.gy", "is.gd", "cutt.ly", "shorturl.at", "t.ly", "ow.ly", "tiny.cc", "s.id"}
RISKY_TLDS = {"top", "xyz", "icu", "click", "live", "cfd", "sbs", "shop", "buzz", "rest", "bond", "vip", "lol",
              "tk", "ml", "ga", "cf", "gq", "support", "help", "online", "site", "win", "loan"}
URGENT = re.compile(r"(?i)\b(urgent|immediately|within 24 hours|final notice|suspended|locked|unusual activity|"
                    r"verify your|confirm your|update (?:your )?(?:payment|address|billing)|redeliver|unpaid toll|"
                    r"outstanding (?:balance|toll)|refund|gift card|wire transfer|you(?:'ve| have) won|claim (?:your|now)|"
                    r"package (?:is )?on hold|delivery (?:attempt|failed))\b")


@dataclass
class Finding:
    code: str
    text: str       # plain English, shown to the user
    points: int = 0
    hard: bool = False


@dataclass
class RuleResult:
    level: str
    score: int
    findings: list[Finding] = field(default_factory=list)
    facts: dict = field(default_factory=dict)  # evidence shown on the result page

    def reasons(self) -> list[dict]:
        return [f.__dict__ for f in self.findings]


def evaluate(url: str | None, message_text: str, signals: dict | None) -> RuleResult:
    findings: list[Finding] = []
    facts: dict = {}
    add = findings.append

    # ---- the message itself -------------------------------------------
    urgent = sorted({m.group(0).lower() for m in URGENT.finditer(message_text or "")})
    if urgent:
        add(Finding("urgent_language", f"The message pressures you to act (\"{urgent[0]}\")", 1 if url else 2))
    msg_brands = brands.mentioned(message_text)

    if not url:  # a message with no link: wording is all we have
        if msg_brands and urgent:
            add(Finding("brand_pressure", f"It claims to be {msg_brands[0]} and asks you to act quickly", 1))
        return _finish(findings, facts, no_link=True)

    # ---- the link ------------------------------------------------------
    s = signals or {}
    host = (urlsplit(url).hostname or "").lower()
    final_url = s.get("final_url") or url
    final_host = (urlsplit(final_url).hostname or "").lower()
    domain = enrich.registered_domain(final_host)
    facts.update(final_url=final_url, final_domain=domain,
                 redirects=max(0, len(s.get("redirect_chain") or []) - 1),
                 chain=[u[:200] for u in (s.get("redirect_chain") or [])[:6]],
                 asks_password=bool(s.get("asks_password")), asks_card=bool(s.get("asks_card")),
                 https=s.get("https"), load_error=s.get("load_error"),
                 screenshot_key=s.get("screenshot_key"))

    if (s.get("load_error") or "").startswith("blocked"):
        add(Finding("blocked_target", "The link tries to reach a private network address, which real websites never do", 5, hard=True))

    if enrich.feed_match([url, final_url], [host, final_host]):
        facts["feed_match"] = True
        add(Finding("phishing_feed", "This website is on a public list of known scam sites", 10, hard=True))

    page_brands = brands.mentioned(f"{s.get('title', '')} {s.get('text', '')}")
    claimed = page_brands or msg_brands
    fake_brand = next((b for b in claimed if not brands.is_official(b, domain)), None)
    if fake_brand:
        facts["brand"] = fake_brand
    asks_secrets = facts["asks_password"] or facts["asks_card"]
    if fake_brand and asks_secrets:
        what = "card number" if facts["asks_card"] else "password"
        add(Finding("brand_mismatch_secrets",
                    f"It says it's {fake_brand} but the website is {domain}, not {fake_brand}'s real site, and it asks for your {what}",
                    8, hard=True))
    elif fake_brand and page_brands:
        add(Finding("brand_mismatch", f"The page uses the name {fake_brand} but the website is {domain}, not {fake_brand}'s real site", 3))

    for b in brands.in_hostname(final_host):
        if not brands.is_official(b, domain):
            add(Finding("brand_in_hostname", f"The web address contains \"{b}\" but isn't {b}'s real website", 3))
            break

    age = enrich.domain_age_days(domain) if domain and not enrich.is_ip(final_host) else None
    facts["domain_age_days"] = age
    if age is not None and age < 30:
        add(Finding("new_domain", f"The website was registered only {age} day{'s' if age != 1 else ''} ago", 3))
        if facts["asks_card"]:
            add(Finding("new_domain_card", "A brand-new website is asking for card details", 5, hard=True))
    elif age is not None and age < 180:
        add(Finding("young_domain", f"The website is only {age // 30} months old", 1))

    if enrich.is_ip(final_host):
        add(Finding("ip_address", "The link uses a bare number address instead of a website name", 2))
    if "xn--" in final_host:
        add(Finding("punycode", "The address uses look-alike foreign characters", 2))
    if final_host.rsplit(".", 1)[-1] in RISKY_TLDS:
        add(Finding("risky_tld", f"It uses an address ending (.{final_host.rsplit('.', 1)[-1]}) that's common in scams", 1))
    if host in SHORTENERS:
        add(Finding("shortener", "The link is shortened, which hides where it really goes", 1))
    if facts["redirects"] >= 2 or (domain and enrich.registered_domain(host) != domain):
        add(Finding("redirects", "The link sends you through other websites before landing", 1))
    if facts["asks_password"] and facts["https"] is False:
        add(Finding("password_no_tls", "It asks for a password over an unencrypted connection", 5, hard=True))
    elif asks_secrets and not fake_brand:
        add(Finding("asks_secrets", "The page asks for a password or card number", 1))
    if s.get("download_attempted"):
        add(Finding("download", "The page tried to download a file to your device", 4))

    return _finish(findings, facts, load_failed=bool(s.get("load_error")) and not s.get("text"))


def _finish(findings: list[Finding], facts: dict, no_link: bool = False, load_failed: bool = False) -> RuleResult:
    score = sum(f.points for f in findings)
    if any(f.hard for f in findings) or score >= 5:
        level = "dangerous"
    elif score >= 2:
        level = "suspicious"
    elif load_failed:
        level = "unknown"
    else:
        level = "likely_safe"
    findings.sort(key=lambda f: (-f.hard, -f.points))
    return RuleResult(level=level, score=score, findings=findings, facts=facts)


def more_severe(a: str, b: str) -> str:
    return a if LEVELS.index(a) >= LEVELS.index(b) else b


def template(result: RuleResult, no_link: bool) -> dict:
    """A plain-English verdict built from the rules alone (used when AI is off or fails)."""
    reasons = [f.text for f in result.findings[:3]]
    because = (" " + ". ".join(reasons) + ".") if reasons else ""
    if result.level == "dangerous":
        return {"level": "dangerous", "headline": "This is very likely a scam. Don't tap the link.",
                "explanation": ("We found clear warning signs." + because).strip(),
                "advice": "Delete the message. If you're worried about your account, contact the company using a phone number or website you already know."}
    if result.level == "suspicious":
        return {"level": "suspicious", "headline": "This looks suspicious. Be careful.",
                "explanation": ("Some things about it are common in scams." + because).strip(),
                "advice": "Don't enter any personal or payment details. Check with the company directly, not through this message."}
    if result.level == "unknown":
        return {"level": "unknown", "headline": "We couldn't open this link safely",
                "explanation": ("The website didn't load in our safe browser, so we couldn't see what it does." + because).strip(),
                "advice": "Treat it as suspicious: don't tap the link. Contact the company using a number or website you already know."}
    what = "message" if no_link else "link"
    return {"level": "likely_safe", "headline": f"We didn't find warning signs in this {what}",
            "explanation": "Nothing we checked looks like a scam, but no check is perfect.",
            "advice": "If it asks for money or personal details, still confirm with the sender another way."}
