from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from html import unescape
from html.parser import HTMLParser
from typing import Any


DEFAULT_SITEMAP_URL = "https://insklad-nt.ru/sitemap-store.xml"
USER_AGENT = "insklad-parser/0.1 (+https://insklad-nt.ru)"
XML_NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}


@dataclass(frozen=True)
class SitemapEntry:
    url: str
    lastmod: datetime | None = None


class TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        text = data.strip()
        if text:
            self.parts.append(text)

    def get_text(self) -> str:
        return re.sub(r"\s+", " ", " ".join(self.parts)).strip()


def fetch_text(url: str, timeout: float = 30.0, retries: int = 3, retry_delay: float = 2.0) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                charset = response.headers.get_content_charset() or "utf-8"
                return response.read().decode(charset, errors="replace")
        except Exception as error:
            last_error = error
            if attempt >= retries:
                break
            time.sleep(retry_delay * (attempt + 1))
    if last_error:
        raise last_error
    raise RuntimeError(f"Failed to fetch {url}")


def parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    normalized = value.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(normalized)
    except ValueError:
        return None


def get_sitemap_entries(
    sitemap_url: str = DEFAULT_SITEMAP_URL,
    timeout: float = 30.0,
    retries: int = 3,
    retry_delay: float = 2.0,
) -> list[SitemapEntry]:
    root = ET.fromstring(fetch_text(sitemap_url, timeout=timeout, retries=retries, retry_delay=retry_delay))
    sitemap_nodes = root.findall("sm:sitemap", XML_NS)

    if sitemap_nodes:
        entries: list[SitemapEntry] = []
        for node in sitemap_nodes:
            loc = node.findtext("sm:loc", default="", namespaces=XML_NS).strip()
            if not loc:
                continue
            entries.extend(get_sitemap_entries(loc, timeout=timeout, retries=retries, retry_delay=retry_delay))
        return entries

    entries = []
    for node in root.findall("sm:url", XML_NS):
        loc = node.findtext("sm:loc", default="", namespaces=XML_NS).strip()
        if not loc:
            continue
        entries.append(SitemapEntry(url=loc, lastmod=parse_datetime(node.findtext("sm:lastmod", namespaces=XML_NS))))
    return entries


def clean_html(value: str | None) -> str | None:
    if not value:
        return None
    parser = TextExtractor()
    parser.feed(unescape(value))
    text = parser.get_text()
    return text or None


def parse_decimal(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value).replace(",", ".")).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None


def parse_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(Decimal(str(value).replace(",", ".")))
    except (InvalidOperation, ValueError):
        return None


def extract_js_object(html: str, variable_name: str = "product") -> dict[str, Any]:
    marker = f"var {variable_name} ="
    start = html.find(marker)
    if start == -1:
        raise ValueError(f"Cannot find JavaScript variable: {variable_name}")

    brace_start = html.find("{", start)
    if brace_start == -1:
        raise ValueError(f"Cannot find object body for: {variable_name}")

    depth = 0
    in_string = False
    escaped = False
    quote = ""

    for index in range(brace_start, len(html)):
        char = html[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                in_string = False
            continue

        if char in ('"', "'"):
            in_string = True
            quote = char
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return json.loads(html[brace_start : index + 1])

    raise ValueError(f"Cannot find end of object for: {variable_name}")


def category_from_url(url: str) -> tuple[str | None, str | None]:
    parsed = urllib.parse.urlparse(url)
    parts = [part for part in parsed.path.split("/") if part]
    if not parts:
        return None, None
    category_slug = parts[0]
    category_url = urllib.parse.urlunparse((parsed.scheme, parsed.netloc, f"/{category_slug}", "", "", ""))
    return category_slug, category_url


def normalize_product(raw: dict[str, Any], source_url: str, sitemap_lastmod: datetime | None) -> dict[str, Any]:
    gallery = raw.get("gallery") if isinstance(raw.get("gallery"), list) else []
    editions = raw.get("editions") if isinstance(raw.get("editions"), list) else []
    first_edition = editions[0] if editions and isinstance(editions[0], dict) else {}
    category_slug, category_url = category_from_url(source_url)
    uid = str(raw.get("uid") or raw.get("serialNumber") or first_edition.get("uid") or source_url.rstrip("/").split("/")[-1])

    return {
        "uid": uid,
        "url": raw.get("url") or source_url,
        "title": raw.get("title") or uid,
        "category_slug": category_slug,
        "category_url": category_url,
        "price": parse_decimal(raw.get("price") or first_edition.get("price")),
        "currency": "RUB",
        "quantity": parse_int(raw.get("quantity") or first_edition.get("quantity")),
        "sku": first_edition.get("sku") or raw.get("sku") or None,
        "external_id": raw.get("externalid"),
        "short_description": clean_html(raw.get("descr")),
        "full_description": clean_html(raw.get("text")),
        "main_image_url": gallery[0].get("img") if gallery and isinstance(gallery[0], dict) else first_edition.get("img"),
        "gallery": gallery,
        "characteristics": raw.get("characteristics") if isinstance(raw.get("characteristics"), list) else [],
        "editions": editions,
        "properties": raw.get("properties") if isinstance(raw.get("properties"), list) else [],
        "raw": raw,
        "sitemap_lastmod": sitemap_lastmod,
    }


def scrape_product(
    entry: SitemapEntry,
    timeout: float = 30.0,
    delay: float = 0.0,
    retries: int = 3,
    retry_delay: float = 2.0,
) -> dict[str, Any]:
    if delay > 0:
        time.sleep(delay)
    html = fetch_text(entry.url, timeout=timeout, retries=retries, retry_delay=retry_delay)
    raw = extract_js_object(html)
    return normalize_product(raw, entry.url, entry.lastmod)


def format_fetch_error(error: Exception) -> str:
    if isinstance(error, urllib.error.HTTPError):
        return f"HTTP {error.code}: {error.reason}"
    if isinstance(error, urllib.error.URLError):
        return f"URL error: {error.reason}"
    return str(error)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
