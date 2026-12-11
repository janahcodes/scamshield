import pytest

from verdict import brands, enrich, rules


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """No network in unit tests: domain age and the phishing feed are faked."""
    ages = {"usps-redelivery-help.top": 3, "parcelpoint-fees.com": 5, "example.com": 10000,
            "usps.com": 10000, "bbc.co.uk": 10000}
    monkeypatch.setattr(enrich, "domain_age_days", lambda d: ages.get(d))
    monkeypatch.setattr(enrich, "feed_match", lambda urls, hosts: "known-bad.xyz" in hosts)


def sig(**kw):
    base = {"final_url": None, "redirect_chain": [], "title": "", "text": "", "asks_password": False,
            "asks_card": False, "https": True, "load_error": None, "download_attempted": False}
    base.update(kw)
    return base


def test_fake_usps_page_asking_for_card_is_dangerous():
    url = "http://usps-redelivery-help.top/track"
    r = rules.evaluate(url, "USPS: your package is on hold", sig(
        final_url=url, redirect_chain=[url], title="USPS Redelivery", text="USPS package fee", asks_card=True, https=False))
    assert r.level == "dangerous"
    codes = {f.code for f in r.findings}
    assert {"brand_mismatch_secrets", "new_domain", "brand_in_hostname"} <= codes
    assert r.facts["brand"] == "USPS"


def test_real_usps_is_safe():
    url = "https://www.usps.com/"
    r = rules.evaluate(url, "", sig(final_url=url, redirect_chain=[url], title="USPS.com - Welcome", text="Track packages"))
    assert r.level == "likely_safe"


def test_known_phishing_site_is_dangerous():
    url = "http://known-bad.xyz/login"
    r = rules.evaluate(url, "", sig(final_url=url, redirect_chain=[url]))
    assert r.level == "dangerous"
    assert r.facts["feed_match"] is True


def test_blocked_internal_target_is_dangerous():
    r = rules.evaluate("http://10.0.0.5/", "", sig(load_error="blocked: 10.0.0.5 points to a private address"))
    assert r.level == "dangerous"


def test_dead_link_is_unknown():
    r = rules.evaluate("https://example.com/gone", "", sig(load_error="the website didn't respond"))
    assert r.level == "unknown"


def test_message_without_link_judged_on_wording():
    r = rules.evaluate(None, "IRS refund: act immediately or your account will be suspended. Reply with your SSN.", None)
    assert r.level in ("suspicious", "dangerous")
    r2 = rules.evaluate(None, "Hi mom, see you at dinner tonight", None)
    assert r2.level == "likely_safe"


def test_more_severe():
    assert rules.more_severe("suspicious", "likely_safe") == "suspicious"
    assert rules.more_severe("likely_safe", "dangerous") == "dangerous"
    assert rules.more_severe("unknown", "suspicious") == "suspicious"


def test_template_has_all_fields():
    for level in rules.LEVELS:
        t = rules.template(rules.RuleResult(level=level, score=0), no_link=False)
        assert t["level"] == level and t["headline"] and t["advice"]


def test_brand_detection():
    assert brands.mentioned("Your PayPal account") == ["PayPal"]
    assert brands.mentioned("chased the bus") == []
    assert brands.in_hostname("paypal-secure-login.com") == ["PayPal"]
    assert enrich.registered_domain("secure.usps.com.track-help.top") == "track-help.top"
    assert enrich.registered_domain("news.bbc.co.uk") == "bbc.co.uk"


def test_s3_hosted_page_is_not_fake_amazon():
    url = "http://scamshield-demo.s3-website.us-east-2.amazonaws.com/recipes.html"
    r = rules.evaluate(url, "", sig(final_url=url, redirect_chain=[url], title="Lemon cake", https=False))
    assert "brand_in_hostname" not in {f.code for f in r.findings}
