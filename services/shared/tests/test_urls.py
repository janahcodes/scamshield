from scamshield_common.urls import extract_urls, host_of, normalize_url, redact, url_hash


def test_finds_explicit_and_bare_links():
    text = ("USPS: your package is on hold. Update now: usps-redelivery-help.top/track?id=88 "
            "or visit https://Example.com/a.")
    assert extract_urls(text) == [
        "http://usps-redelivery-help.top/track?id=88",
        "https://example.com/a",
    ]


def test_www_link_and_trailing_punctuation():
    assert extract_urls("Go to www.amaz0n-help.com/login!") == ["http://www.amaz0n-help.com/login"]


def test_ignores_email_addresses_and_dedupes():
    text = "Email help@bank.com or go to bit.ly/abc and bit.ly/abc"
    assert extract_urls(text) == ["http://bit.ly/abc"]


def test_limit():
    text = " ".join(f"site{i}.com" for i in range(10))
    assert len(extract_urls(text, limit=3)) == 3


def test_normalize():
    assert normalize_url("HTTPS://Evil.TOP") == "https://evil.top/"
    assert normalize_url("ftp://x.com") is None
    assert normalize_url("http://x.com/#frag") == "http://x.com/"


def test_hash_is_stable():
    assert url_hash("http://a.com/") == url_hash("http://a.com/")
    assert len(url_hash("http://a.com/")) == 32


def test_redact_personal_details():
    out = redact("Call 212-555-0187 or (646) 555 0199, email jo@x.com, card 4111 1111 1111 1111")
    assert "555" not in out and "jo@x.com" not in out and "4111" not in out
    assert "[phone]" in out and "[email]" in out and "[number]" in out


def test_host_of():
    assert host_of("http://A.b.com:8080/x") == "a.b.com"
    assert host_of(None) == ""


def test_receive_survives_a_failed_call():
    from botocore.exceptions import EndpointConnectionError
    from scamshield_common import aws

    class Broken:
        def receive_message(self, **kw):
            raise EndpointConnectionError(endpoint_url="http://sqs")

    class Fine:
        def receive_message(self, **kw):
            return {"Messages": [{"Body": "{}"}]}

    assert aws.receive(Broken(), pause_s=0, QueueUrl="q") == []
    assert aws.receive(Fine(), QueueUrl="q") == [{"Body": "{}"}]
