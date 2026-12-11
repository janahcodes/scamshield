"""Brands scammers most often pretend to be, and the domains they really use.

If a page talks about USPS but isn't on usps.com, that mismatch is one of the
strongest scam signals there is. "ParcelPoint" is the made-up brand used by
this project's own test pages (demo-sites/), so the demo never imitates a
real company.
"""
from __future__ import annotations

import re

BRANDS: dict[str, tuple[list[str], list[str]]] = {
    # name: (phrases that mention it, official registered domains)
    "USPS": (["usps", "postal service", "u.s. postal"], ["usps.com", "usps.gov"]),
    "FedEx": (["fedex"], ["fedex.com"]),
    "DHL": (["dhl"], ["dhl.com", "dhl.de"]),
    # amazonaws.com / cloudfront.net are Amazon's own hosting domains (our demo pages live there).
    "Amazon": (["amazon"], ["amazon.com", "amazon.co.uk", "amazon.ca", "amazon.de", "amazon.in", "amazonaws.com", "cloudfront.net"]),
    "PayPal": (["paypal"], ["paypal.com"]),
    "Apple": (["apple id", "icloud", "apple support"], ["apple.com", "icloud.com"]),
    "Netflix": (["netflix"], ["netflix.com"]),
    "Microsoft": (["microsoft", "office 365", "outlook"], ["microsoft.com", "live.com", "office.com", "outlook.com", "microsoftonline.com"]),
    "Chase": (["chase bank", "jpmorgan chase", "chase online"], ["chase.com"]),
    "Bank of America": (["bank of america"], ["bankofamerica.com"]),
    "Wells Fargo": (["wells fargo"], ["wellsfargo.com"]),
    "IRS": (["internal revenue service", "irs refund", "irs.gov"], ["irs.gov"]),
    "E-ZPass": (["e-zpass", "ezpass"], ["e-zpassny.com", "ezpassnj.com", "e-zpassiag.com", "ezpassva.com"]),
    "Social Security": (["social security administration"], ["ssa.gov"]),
    "Medicare": (["medicare"], ["medicare.gov"]),
    "ParcelPoint": (["parcelpoint"], ["parcelpoint.example"]),
}


def mentioned(text: str) -> list[str]:
    t = (text or "").lower()
    return [name for name, (phrases, _) in BRANDS.items()
            if any(re.search(r"(?<![a-z])" + re.escape(p) + r"(?![a-z])", t) for p in phrases)]


def is_official(brand: str, registered_domain: str) -> bool:
    return registered_domain in BRANDS[brand][1]


def in_hostname(host: str) -> list[str]:
    """Brands whose name appears inside a hostname, e.g. usps-redelivery.top."""
    h = (host or "").lower().replace("-", "").replace(".", "")
    out = []
    for name, (phrases, _) in BRANDS.items():
        key = phrases[0].replace(" ", "").replace("-", "").replace(".", "")
        if len(key) >= 4 and key in h:
            out.append(name)
    return out
