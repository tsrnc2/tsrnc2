#!/usr/bin/env python3
"""Validate the static C/C++ consulting site with only the Python standard library."""

from __future__ import annotations

import argparse
import json
import os
import posixpath
from datetime import datetime, timezone
import re
import sys
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qs, unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
BASE_URL = "https://jacob-wood-cpp-consulting.onrender.com"
SALE_END = datetime.fromisoformat("2027-01-01T00:00:00-08:00").astimezone(timezone.utc)

PRIMARY_PAGES = {
    "index.html": f"{BASE_URL}/",
    "kludge-wagon.html": f"{BASE_URL}/kludge-wagon.html",
    "watch.html": f"{BASE_URL}/watch.html",
    "cast.html": f"{BASE_URL}/cast.html",
    "cheatsheets.html": f"{BASE_URL}/cheatsheets.html",
    "course.html": f"{BASE_URL}/course.html",
    "experience.html": f"{BASE_URL}/experience.html",
    "checkout.html": f"{BASE_URL}/checkout.html",
}
BASIC_PAGES = {
    "basic/index.html": ("index.html", f"{BASE_URL}/"),
    "basic/kludge-wagon.html": ("kludge-wagon.html", f"{BASE_URL}/kludge-wagon.html"),
    "basic/watch.html": ("watch.html", f"{BASE_URL}/watch.html"),
    "basic/cast.html": ("cast.html", f"{BASE_URL}/cast.html"),
    "basic/cheatsheets.html": ("cheatsheets.html", f"{BASE_URL}/cheatsheets.html"),
    "basic/course.html": ("course.html", f"{BASE_URL}/course.html"),
    "basic/experience.html": ("experience.html", f"{BASE_URL}/experience.html"),
    "basic/checkout.html": ("checkout.html", f"{BASE_URL}/checkout.html"),
}
# App-store privacy policies. They have no Basic HTML mirror.
PRIVACY_PAGES = {
    "kludge-wagon-privacy.html": f"{BASE_URL}/kludge-wagon-privacy.html",
    "contract-floor-privacy.html": f"{BASE_URL}/contract-floor-privacy.html",
    "space-profiteer-privacy.html": f"{BASE_URL}/space-profiteer-privacy.html",
    "pity-please-privacy.html": f"{BASE_URL}/pity-please-privacy.html",
}
# The sitemap must list these. Other privacy pages may be listed too; nothing else may.
SITEMAP_REQUIRED = {*PRIMARY_PAGES.values(), PRIVACY_PAGES["kludge-wagon-privacy.html"]}
SITEMAP_ALLOWED = SITEMAP_REQUIRED | set(PRIVACY_PAGES.values())
REQUIRED_FILES = {
    *PRIMARY_PAGES,
    *BASIC_PAGES,
    *PRIVACY_PAGES,
    "404.html",
    "styles.css",
    "app.js",
    "sale.js",
    "checkout.js",
    "checkout-config.js",
    "favicon.svg",
    "site.webmanifest",
    "robots.txt",
    "sitemap.xml",
    "README.md",
    "DEPLOYMENT.md",
}

ALLOWED_EXTERNAL_SCHEMES = {"http", "https", "mailto", "tel"}
CARD_FIELD_NAMES = {
    "card", "cardnumber", "card-number", "cc-number", "cc-exp", "cc-csc",
    "cvc", "cvv", "expiry", "expiration",
}


class SiteHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.attrs: list[tuple[str, dict[str, str]]] = []
        self.ids: set[str] = set()
        self.names: set[str] = set()
        self.hrefs: list[str] = []
        self.srcs: list[str] = []
        self.scripts = 0
        self.styles = 0
        self.title_depth = 0
        self.title_text: list[str] = []
        self.html_lang = ""
        self.meta: list[dict[str, str]] = []
        self.links: list[dict[str, str]] = []
        self.inputs: list[dict[str, str]] = []
        self.media_tags: list[str] = []
        self.copy: list[str] = []
        self.json_ld: list[str] = []
        self.script_type: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key.lower(): (value or "") for key, value in attrs}
        tag = tag.lower()
        self.attrs.append((tag, values))
        if tag == "html":
            self.html_lang = values.get("lang", "")
        if "id" in values:
            self.ids.add(values["id"])
        if "name" in values:
            self.names.add(values["name"])
        if "href" in values:
            self.hrefs.append(values["href"])
        if "src" in values:
            self.srcs.append(values["src"])
        if tag == "script":
            self.scripts += 1
            self.script_type = values.get("type", "").lower()
            if self.script_type == "application/ld+json":
                self.json_ld.append("")
        elif tag == "style":
            self.styles += 1
        elif tag == "title":
            self.title_depth += 1
        elif tag == "meta":
            self.meta.append(values)
        elif tag == "link":
            self.links.append(values)
        elif tag == "input":
            self.inputs.append(values)
        elif tag in {"img", "picture", "video", "audio", "canvas", "svg"}:
            self.media_tags.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "script":
            self.script_type = None
        if tag.lower() == "title" and self.title_depth:
            self.title_depth -= 1

    def handle_data(self, data: str) -> None:
        if self.script_type == "application/ld+json":
            self.json_ld[-1] += data
        elif self.script_type is None:
            self.copy.append(data)
        if self.title_depth:
            self.title_text.append(data)


def parse_html(path: str) -> SiteHTMLParser:
    parser = SiteHTMLParser()
    parser.feed((ROOT / path).read_text(encoding="utf-8"))
    parser.close()
    return parser


def meta_content(parser: SiteHTMLParser, key: str, value: str) -> str | None:
    key = key.lower()
    value = value.lower()
    for row in parser.meta:
        if row.get(key, "").lower() == value:
            return row.get("content")
    return None


def link_href(parser: SiteHTMLParser, rel_value: str) -> str | None:
    wanted = rel_value.lower()
    for row in parser.links:
        rels = {part.lower() for part in row.get("rel", "").split()}
        if wanted in rels:
            return row.get("href")
    return None


def normalized_target(source: str, raw_url: str) -> tuple[str | None, str]:
    parsed = urlsplit(raw_url)
    scheme = parsed.scheme.lower()
    if scheme:
        if scheme not in ALLOWED_EXTERNAL_SCHEMES:
            raise ValueError(f"unsupported URL scheme {scheme!r}")
        return None, parsed.fragment
    if raw_url.startswith("//"):
        return None, parsed.fragment

    raw_path = parsed.path
    if not raw_path:
        target = source
    elif raw_path.startswith("/"):
        target = raw_path.lstrip("/")
    else:
        target = posixpath.join(str(PurePosixPath(source).parent), raw_path)

    target = posixpath.normpath(target)
    if target in {"", "."}:
        target = "index.html"
    if target.startswith("../") or target == "..":
        raise ValueError("path escapes repository root")
    if target.endswith("/"):
        target += "index.html"
    return target, parsed.fragment


def valid_stripe_link(value: str) -> bool:
    if not value:
        return True
    if re.search(r"[\x00-\x20\x7f]", value):
        return False
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        return False
    return (
        parsed.scheme == "https"
        and parsed.hostname == "buy.stripe.com"
        and parsed.username is None
        and parsed.password is None
        and port is None
        and re.fullmatch(r"/[A-Za-z0-9_]+", parsed.path or "") is not None
    )


# Fixed post-sale amounts. Check the price beside each label, not just the
# presence of all three dollar strings somewhere in the HTML.
BASIC_PRICES = ("Single 60-minute lesson: $100 USD", "14-lesson course: $1,000 USD")
PRICE_LABELS = {
    "index.html": ("Private lesson $100", "14-session course $1,000"),
    "checkout.html": (
        "single lesson $100", "14 lessons $1,000", "vs 14 singles $400 less",
        "Single lesson $100", "14-lesson course $1,000",
        "1 × 60 minutes · $100 USD", "14 × 90 minutes + capstone defense · $1,000 USD",
        "one lesson ($100)", "the course ($1,000)",
    ),
    "basic/index.html": BASIC_PRICES,
    "basic/checkout.html": BASIC_PRICES,
    "basic/cheatsheets.html": ("Single lesson $100", "course $1,000"),
    "basic/experience.html": ("Lessons: $100", "14-session course $1,000"),
    "basic/course.html": ("course is $1,000", "Single lessons are $100"),
    "course.html": ("It is $1,000",),
    "watch.html": ("$100 private lessons", "course ($1,000)"),
}
SAVINGS = "$400 less than 14 individual lessons"
EXPIRED = re.compile(
    r"new\s+year\s+sale|60\s*%\s*off|claim the price|sale\s+ends?|"
    r"dec(?:ember)?\s+31,?\s+2026|\$\s*400\b(?!\s+less\b)", re.I
)


def validate_offers(name, parser, check):
    expected = {"Course": "1000", "Service": "100"}
    found = []
    for block in parser.json_ld:
        try:
            data = json.loads(block)
        except ValueError:
            check(False, f"{name}: invalid JSON-LD")
            continue
        graph = data.get("@graph") if isinstance(data, dict) else None
        if not isinstance(graph, list) or not all(isinstance(node, dict) for node in graph):
            check(False, f"{name}: invalid JSON-LD graph")
            continue
        for node in graph:
            kind = node.get("@type")
            if not isinstance(kind, str) or kind not in expected:
                check("offers" not in node, f"{name}: unexpected JSON-LD offer")
                continue
            found.append(kind)
            offer = node.get("offers")
            check(
                isinstance(offer, dict) and offer.get("@type") == "Offer"
                and str(offer.get("price")) == expected[kind]
                and offer.get("priceCurrency") == "USD"
                and "priceValidUntil" not in offer and "validThrough" not in offer,
                f"{name}: wrong {kind} offer, expected USD {expected[kind]} without expiry",
            )
    if name == "index.html" or found:
        check(sorted(found) == sorted(expected), f"{name}: expected one Course and one Service offer")


def validate_pricing(name, parser, check):
    copy = " ".join(" ".join(parser.copy).split()).replace("$ ", "$")
    for label in PRICE_LABELS.get(name, ()):
        check(re.search(re.escape(label) + r"(?!\d|[.,]\d)", copy) is not None,
              f"{name}: expected {label!r}")
    if name in {"index.html", "checkout.html", "basic/index.html", "basic/checkout.html", "course.html"}:
        check(copy.count(SAVINGS) == (2 if name == "checkout.html" else 1),
              f"{name}: incorrect package savings")
    for meta in parser.meta:
        content = meta.get("content", "")
        check(not EXPIRED.search(content) and "$400" not in content, f"{name}: expired metadata")
    if name in {"index.html", "checkout.html", "basic/checkout.html"}:
        fields = [("name", "description")]
        if not name.startswith("basic/"):
            fields.append(("property", "og:description"))
        for key, field in fields:
            desc = meta_content(parser, key, field) or ""
            check(re.findall(r"\$[\d,]+(?:\.\d+)?", desc) == ["$100", "$1,000"],
                  f"{name}: wrong {field} prices")
    check(not EXPIRED.search(copy), f"{name}: expired sale copy or $400 offer")
    for _, attrs in parser.attrs:
        check(not any(key.startswith("data-sale-") for key in attrs)
              and not any(EXPIRED.search(unquote(value)) for value in attrs.values()),
              f"{name}: expired sale attribute")
    validate_offers(name, parser, check)
    if name == "checkout.html":
        by_id = {attrs["id"]: attrs for _, attrs in parser.attrs if "id" in attrs}
        check("hidden" in by_id.get("planPicker", {}) and "emailOrder" in by_id
              and "hidden" not in by_id["emailOrder"], "checkout.html: unsafe static fallback")
        for product, title in (("single", "Single C/C++ Lesson"), ("course", "14-Lesson C/C++ Course")):
            url = urlsplit(by_id.get(product + "Inquiry", {}).get("href", ""))
            check(url.scheme == "mailto" and url.path.lower() == "jacob.w.wood.cs@gmail.com"
                  and parse_qs(url.query).get("subject") == [title + " inquiry"],
                  f"checkout.html: wrong {product} inquiry")
            check(product + "Amount" in by_id, f"checkout.html: missing {product} amount")
        check("checkout.js" in parser.srcs, "checkout.html: missing checkout script")


def main(*, publication=False) -> int:
    errors: list[str] = []
    warnings: list[str] = []

    def check(condition: bool, message: str) -> None:
        if not condition:
            errors.append(message)

    if datetime.now(timezone.utc) < SALE_END:
        hold = "Post-sale site is for publication only from 2027-01-01 08:00 UTC (midnight Pacific)."
        if publication:
            errors.append(hold)
        else:
            warnings.append(hold)

    for relative in sorted(REQUIRED_FILES):
        check((ROOT / relative).is_file(), f"missing required file: {relative}")

    html_paths = sorted(path.relative_to(ROOT).as_posix()
                        for path in (*ROOT.glob("*.html"), *(ROOT / "basic").glob("*.html")))
    parsed_docs: dict[str, SiteHTMLParser] = {}
    for relative in html_paths:
        if (ROOT / relative).is_file():
            try:
                parsed_docs[relative] = parse_html(relative)
            except Exception as exc:  # pragma: no cover - defensive CI output
                errors.append(f"{relative}: HTML parsing failed: {exc}")

    for relative, parser in parsed_docs.items():
        validate_pricing(relative, parser, check)
        check(parser.html_lang.lower().startswith("en"), f"{relative}: missing English html lang")
        check(bool("".join(parser.title_text).strip()), f"{relative}: missing title")
        check(
            any(row.get("charset", "").lower() == "utf-8" for row in parser.meta),
            f"{relative}: missing UTF-8 charset",
        )
        check(
            meta_content(parser, "name", "viewport") is not None,
            f"{relative}: missing viewport meta",
        )

        for field in parser.inputs:
            input_type = field.get("type", "text").lower()
            name = field.get("name", "").lower()
            autocomplete = field.get("autocomplete", "").lower()
            sensitive = (
                input_type in {"number", "tel", "password"}
                or name in CARD_FIELD_NAMES
                or autocomplete.startswith("cc-")
            )
            check(not sensitive, f"{relative}: local payment/card input is prohibited: {field}")

    for relative, expected_canonical in PRIMARY_PAGES.items():
        parser = parsed_docs.get(relative)
        if parser is None:
            continue
        check(link_href(parser, "canonical") == expected_canonical, f"{relative}: wrong canonical URL")
        check(link_href(parser, "stylesheet") == "styles.css", f"{relative}: missing main stylesheet")
        check("app.js" in parser.srcs, f"{relative}: missing app.js")
        basic_target = f"basic/{relative}"
        check(
            any(urlsplit(href).path == basic_target for href in parser.hrefs),
            f"{relative}: missing Basic HTML link to {basic_target}",
        )

    for relative, expected_canonical in PRIVACY_PAGES.items():
        parser = parsed_docs.get(relative)
        if parser is None:
            continue
        check(link_href(parser, "canonical") == expected_canonical, f"{relative}: wrong canonical URL")
        check(link_href(parser, "stylesheet") == "styles.css", f"{relative}: missing main stylesheet")

    for relative, (graphics_name, expected_canonical) in BASIC_PAGES.items():
        parser = parsed_docs.get(relative)
        if parser is None:
            continue
        check(link_href(parser, "canonical") == expected_canonical, f"{relative}: wrong canonical URL")
        robots = meta_content(parser, "name", "robots") or ""
        check("noindex" in robots.lower(), f"{relative}: Basic HTML mirror must be noindex")
        check(parser.scripts == 0, f"{relative}: Basic HTML mirror contains script tags")
        check(parser.styles == 0, f"{relative}: Basic HTML mirror contains style tags")
        check(link_href(parser, "stylesheet") is None, f"{relative}: Basic HTML mirror loads CSS")
        check(not parser.media_tags, f"{relative}: Basic HTML mirror contains media: {parser.media_tags}")
        expected_graphics = f"../{graphics_name}"
        check(
            any(urlsplit(href).path == expected_graphics for href in parser.hrefs),
            f"{relative}: missing graphics-version link to {expected_graphics}",
        )

    all_known_files = {
        path.relative_to(ROOT).as_posix()
        for path in ROOT.rglob("*")
        if path.is_file() and ".git" not in path.parts
    }
    for relative, parser in parsed_docs.items():
        for attribute, raw_url in [("href", url) for url in parser.hrefs] + [
            ("src", url) for url in parser.srcs
        ]:
            try:
                target, fragment = normalized_target(relative, raw_url)
            except ValueError as exc:
                errors.append(f"{relative}: invalid {attribute}={raw_url!r}: {exc}")
                continue
            if target is None:
                continue
            check(target in all_known_files, f"{relative}: broken {attribute} target {raw_url!r} -> {target}")
            if target == "checkout.html":
                query = parse_qs(urlsplit(raw_url).query, keep_blank_values=True)
                if "product" in query:
                    check(query["product"] in (["single"], ["course"]),
                          f"{relative}: invalid checkout product {raw_url!r}")
            if fragment and target in parsed_docs:
                target_parser = parsed_docs[target]
                check(
                    fragment in target_parser.ids or fragment in target_parser.names,
                    f"{relative}: broken fragment {raw_url!r}",
                )

    checkout_js = (ROOT / "checkout.js").read_text(encoding="utf-8")
    for filename in ("sale.js", "checkout.js"):
        script = (ROOT / filename).read_text(encoding="utf-8")
        check(not re.search(r"courseSale|COURSE_SALE|salePrice|salechange|saleOn|New Year sale", script),
              f"{filename}: retired sale logic remains")
    check("buy.stripe.com" in checkout_js, "checkout.js: Stripe hostname boundary missing")
    check("window.location.assign" in checkout_js, "checkout.js: user-initiated checkout navigation missing")

    config_text = (ROOT / "checkout-config.js").read_text(encoding="utf-8")
    entries = dict(re.findall(r"\b(single|courseSale|course)\s*:\s*\"([^\"]*)\"", config_text))
    for key in ("single", "courseSale", "course"):
        check(key in entries, f"checkout-config.js: missing {key!r} entry")
        if key in entries:
            check(valid_stripe_link(entries[key]), f"checkout-config.js: invalid {key} Stripe URL")
    check(not entries.get("courseSale"), "checkout-config.js: retired sale link must stay blank")
    filled = [value for value in entries.values() if value]
    check(len(filled) == len(set(filled)), "checkout-config.js: the same Stripe link is used for two prices")
    if filled:
        warnings.append(
            "Stripe links are configured; provider-side product, amount, currency, sale expiry, "
            "and payment status still require independent verification."
        )
    else:
        warnings.append("Stripe links are blank; online payment remains safely fail-closed.")

    try:
        manifest = json.loads((ROOT / "site.webmanifest").read_text(encoding="utf-8"))
        check(manifest.get("start_url") == "./index.html", "site.webmanifest: unexpected start_url")
        check(bool(manifest.get("icons")), "site.webmanifest: icons missing")
    except (OSError, json.JSONDecodeError) as exc:
        errors.append(f"site.webmanifest: invalid JSON: {exc}")

    try:
        tree = ET.parse(ROOT / "sitemap.xml")
        namespace = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        urls = {node.text for node in tree.findall(".//sm:loc", namespace)}
        missing = SITEMAP_REQUIRED - urls
        unexpected = urls - SITEMAP_ALLOWED
        check(not missing, f"sitemap.xml: missing {sorted(missing)}")
        check(not unexpected, f"sitemap.xml: unexpected {sorted(map(str, unexpected))}")
    except (OSError, ET.ParseError) as exc:
        errors.append(f"sitemap.xml: invalid XML: {exc}")

    robots = (ROOT / "robots.txt").read_text(encoding="utf-8")
    check("User-agent: *" in robots, "robots.txt: missing wildcard user-agent")
    check("Allow: /" in robots, "robots.txt: missing Allow directive")
    check(f"Sitemap: {BASE_URL}/sitemap.xml" in robots, "robots.txt: wrong sitemap URL")

    if warnings:
        for warning in warnings:
            print(f"WARNING: {warning}", file=sys.stderr)

    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        print(f"Site validation failed with {len(errors)} error(s).", file=sys.stderr)
        return 1

    print(
        "Site validation passed: "
        f"{len(REQUIRED_FILES)} required files, {len(parsed_docs)} HTML pages, "
        "internal links/fragments, canonical metadata, pricing, sale state, "
        "checkout safety, manifest, robots, and sitemap."
    )
    return 0


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--publication", action="store_true", help="Enforce the Pacific publication cutoff")
    args = cli.parse_args()
    branch_push = (os.getenv("GITHUB_EVENT_NAME") == "push"
                   and os.getenv("GITHUB_REF") == "refs/heads/cpp-consulting-site")
    raise SystemExit(main(publication=args.publication or branch_push))
