import pytest

from sandbox import guard


@pytest.mark.parametrize("url", [
    "http://169.254.169.254/latest/meta-data/",   # EC2 instance metadata
    "http://169.254.170.2/v2/credentials/abc",     # ECS task credentials
    "http://10.50.3.7:8000/",                      # inside our VPC (also a blocked port)
    "http://10.50.3.7/",
    "http://192.168.1.1/",
    "http://127.0.0.1/",
    "http://localhost/",
    "http://[::1]/",
    "http://[::ffff:10.0.0.1]/",                   # IPv4-mapped IPv6 trick
    "http://0.0.0.0/",
    "file:///etc/passwd",
    "javascript:alert(1)",
    "http://example.com:8080/",                    # unusual port
    "http://no-such-host.invalid/",                # does not resolve
])
def test_blocks_internal_and_odd_targets(url):
    with pytest.raises(guard.Blocked):
        guard.check_url(url)


def test_allows_public_sites(monkeypatch):
    monkeypatch.setattr(guard.socket, "getaddrinfo",
                        lambda host, *a, **k: [(None, None, None, None, ("93.184.215.14", 0))])
    guard.check_url("https://example.com/")
    guard.check_url("http://example.com:80/x")


def test_dns_answer_pointing_inside_is_blocked(monkeypatch):
    # A public-looking name whose DNS record points at a private address.
    monkeypatch.setattr(guard.socket, "getaddrinfo",
                        lambda host, *a, **k: [(None, None, None, None, ("10.0.0.5", 0))])
    with pytest.raises(guard.Blocked, match="private address"):
        guard.check_url("http://totally-legit.example/")


def test_local_allowlist(monkeypatch):
    monkeypatch.setattr(guard, "ALLOW_HOSTS", {"demo-sites"})
    guard.check_url("http://demo-sites/track.html")


def test_data_urls_never_leave_the_browser():
    guard.check_url("data:text/html,hello")


def test_dns_cache_is_used(monkeypatch):
    calls = []

    def fake(host, *a, **k):
        calls.append(host)
        return [(None, None, None, None, ("8.8.8.8", 0))]
    monkeypatch.setattr(guard.socket, "getaddrinfo", fake)
    cache = {}
    guard.check_url("https://a.example/1", cache)
    guard.check_url("https://a.example/2", cache)
    assert calls == ["a.example"]
