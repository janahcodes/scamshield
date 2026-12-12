"""Open one link in a fresh, throwaway browser context and record what happens.

"Detonate" is the security term for running something suspicious in an
isolated place to watch what it does. For each link we:
  - open a brand-new browser context (no cookies, storage or history shared
    with any other check), pretending to be a phone, because many scam kits
    only show their page to mobile visitors;
  - follow redirects and JavaScript navigations for a few seconds;
  - record the redirect chain, the final address, the TLS certificate,
    whether the page asks for a password or card number, and a screenshot;
  - never type anything, never submit a form, never keep a download.
The context is closed afterwards, so nothing carries over to the next link.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field

from playwright.sync_api import Browser, Error as PlaywrightError, TimeoutError as PlaywrightTimeout

from . import guard

NAV_TIMEOUT_MS = int(os.environ.get("NAV_TIMEOUT_MS", "15000"))
SETTLE_MS = int(os.environ.get("SETTLE_MS", "2500"))  # time for JavaScript redirects
TEXT_LIMIT = 3000

# Runs inside the page after it loads. Reads the page; changes nothing.
_INSPECT_JS = """() => {
  const inputs = [...document.querySelectorAll('input, select')];
  const describe = i => [i.type, i.name, i.id, i.autocomplete, i.placeholder,
                         i.getAttribute('aria-label')].join(' ').toLowerCase();
  const card = /cc-|card|cvv|cvc|expir|security code/;
  const pass = /password|passcode|\\bpin\\b|one-time|otp|ssn|social security/;
  return {
    title: document.title || '',
    text: (document.body ? document.body.innerText : '').replace(/\\s+/g, ' ').slice(0, %d),
    asks_password: inputs.some(i => i.type === 'password' || pass.test(describe(i))),
    asks_card: inputs.some(i => card.test(describe(i))),
    input_count: inputs.length,
    form_actions: [...document.forms].map(f => f.action || '').slice(0, 10),
  };
}""" % TEXT_LIMIT


@dataclass
class Result:
    url: str
    final_url: str | None = None
    redirect_chain: list[str] = field(default_factory=list)
    http_status: int | None = None
    https: bool | None = None
    tls_issuer: str | None = None
    title: str = ""
    text: str = ""
    asks_password: bool = False
    asks_card: bool = False
    input_count: int = 0
    form_actions: list[str] = field(default_factory=list)
    requests: int = 0
    blocked_requests: list[dict] = field(default_factory=list)
    download_attempted: bool = False
    popups: int = 0
    load_error: str | None = None
    seconds: float = 0.0
    screenshot: bytes | None = None

    def signals(self) -> dict:
        """Everything except the screenshot bytes, for the verdict queue."""
        d = dict(self.__dict__)
        d.pop("screenshot")
        return d


def detonate(browser: Browser, url: str, device: dict) -> Result:
    res = Result(url=url)
    t0 = time.monotonic()
    dns_cache: dict = {}

    try:
        guard.check_url(url, dns_cache)
    except guard.Blocked as e:
        res.load_error = f"blocked: {e}"
        res.seconds = time.monotonic() - t0
        return res

    context = browser.new_context(
        **device,
        accept_downloads=False,     # downloads are cancelled, never written to disk
        java_script_enabled=True,   # needed: most scam pages are built with JavaScript
        bypass_csp=False,
        service_workers="block",    # nothing may keep running after the page closes
        ignore_https_errors=True,   # we record bad certificates rather than refuse them
    )
    try:
        def on_route(route):
            res.requests += 1
            try:
                guard.check_url(route.request.url, dns_cache)
            except guard.Blocked as e:
                if len(res.blocked_requests) < 20:
                    res.blocked_requests.append({"url": route.request.url[:200], "reason": str(e)})
                return route.abort("blockedbyclient")
            return route.continue_()

        context.route("**/*", on_route)
        page = context.new_page()
        page.on("dialog", lambda d: d.dismiss())                 # alert("Your account is locked!")
        page.on("download", lambda d: _note_download(res, d))
        context.on("page", lambda p: _close_popup(res, p, page))  # window.open(...)

        def on_nav(frame):
            if frame == page.main_frame and (not res.redirect_chain or res.redirect_chain[-1] != frame.url):
                res.redirect_chain.append(frame.url)
        page.on("framenavigated", on_nav)

        response = None
        try:
            response = page.goto(url, wait_until="load", timeout=NAV_TIMEOUT_MS)
        except PlaywrightTimeout:
            res.load_error = "the page took too long to load"
        except PlaywrightError as e:
            res.load_error = _short_error(str(e))

        if response is not None:
            # Server-side redirects (301/302) before the first page loaded.
            hops, req = [], response.request.redirected_from
            while req is not None:
                hops.append(req.url)
                req = req.redirected_from
            res.redirect_chain = list(reversed(hops)) + [u for u in res.redirect_chain if u not in hops]
            res.http_status = response.status
            try:
                tls = response.security_details()
            except PlaywrightError:
                tls = None
            if tls:
                res.tls_issuer = tls.get("issuer")

        if res.load_error is None or res.redirect_chain:
            page.wait_for_timeout(SETTLE_MS)  # let JavaScript redirects happen
            # If a redirect fires while we read the page (likelier on a busy
            # machine), the read fails; wait for the new page and read that.
            # Before this, such a check was scored with no form facts and a
            # card-stealing page could come back "looks safe".
            for _ in range(3):
                try:
                    page.wait_for_load_state("load", timeout=5000)
                    info = page.evaluate(_INSPECT_JS)
                    for k, v in info.items():
                        setattr(res, k, v)
                    break
                except PlaywrightError:
                    page.wait_for_timeout(1000)
            try:
                res.screenshot = page.screenshot(type="jpeg", quality=60, timeout=5000)
            except PlaywrightError:
                pass

        res.final_url = page.url if page.url not in ("about:blank", "") else None
        if res.final_url:
            res.https = res.final_url.startswith("https://")
    finally:
        context.close()  # throw the whole browser profile away
        res.seconds = round(time.monotonic() - t0, 2)
    return res


def _note_download(res: Result, download) -> None:
    res.download_attempted = True
    try:
        download.cancel()
    except PlaywrightError:
        pass


def _close_popup(res: Result, popup, main_page) -> None:
    if popup != main_page:
        res.popups += 1
        try:
            popup.close()
        except PlaywrightError:
            pass


def _short_error(msg: str) -> str:
    msg = msg.split("\n")[0]
    for code, text in (
        ("ERR_NAME_NOT_RESOLVED", "the website's address doesn't exist (it may have been taken down)"),
        ("ERR_CONNECTION_REFUSED", "the website refused the connection"),
        ("ERR_CONNECTION_TIMED_OUT", "the website didn't respond"),
        ("ERR_BLOCKED_BY_CLIENT", "blocked: the link points somewhere our browser may not go"),
        ("ERR_CERT", "the website's security certificate is invalid"),
    ):
        if code in msg:
            return text
    return msg[:160]
