"""Network guard: which addresses the sandbox browser may contact.

A scam page is hostile code running inside our network. Besides stealing
nothing (there is nothing in the browser to steal), the main risk is
server-side request forgery: the page makes the browser call something only
reachable from inside AWS, such as the task's credentials endpoint
(169.254.170.2), the instance metadata service (169.254.169.254) or our own
API's private address.

This guard is the first of three layers (see docs/report.md, "Isolation"):
  1. here: every request the page makes is checked before it leaves Chromium;
  2. the sandbox subnet's network ACL denies all traffic to the VPC's own range;
  3. the sandbox security group allows outbound ports 80 and 443 only.
Layers 2 and 3 still hold if a page finds a way around this check (for
example DNS rebinding between our lookup and Chromium's).
"""
from __future__ import annotations

import ipaddress
import os
import socket
from urllib.parse import urlsplit

ALLOWED_PORTS = {None, 80, 443}
# Local development only: lets the browser reach the demo-sites container,
# which lives on a private Docker network. Never set in AWS.
ALLOW_HOSTS = {h.strip().lower() for h in os.environ.get("SANDBOX_ALLOW_HOSTS", "").split(",") if h.strip()}


class Blocked(Exception):
    """The browser must not contact this address."""


def check_url(url: str, cache: dict | None = None) -> None:
    """Raise Blocked unless `url` is an http(s) URL on a public internet address."""
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme in ("data", "blob", "about"):
        return  # never leaves the browser
    if scheme not in ("http", "https"):
        raise Blocked(f"scheme {scheme or '(none)'} not allowed")
    host = (parts.hostname or "").lower()
    if not host:
        raise Blocked("no host")
    try:
        port = parts.port
    except ValueError:
        raise Blocked("invalid port")
    if port not in ALLOWED_PORTS:
        raise Blocked(f"port {port} not allowed")
    if host in ALLOW_HOSTS:
        return
    for ip in resolve(host, cache):
        if not is_public(ip):
            raise Blocked(f"{host} points to a private address ({ip})")


def resolve(host: str, cache: dict | None = None) -> list[str]:
    if cache is not None and host in cache:
        return cache[host]
    try:
        ipaddress.ip_address(host)
        ips = [host]  # already an IP literal
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
        except socket.gaierror:
            raise Blocked(f"{host} does not exist (DNS lookup failed)")
        ips = sorted({info[4][0] for info in infos})
    if cache is not None:
        cache[host] = ips
    return ips


def is_public(ip: str) -> bool:
    addr = ipaddress.ip_address(ip.split("%")[0])
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return addr.is_global and not addr.is_multicast
