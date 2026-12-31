"""NOVA Web v1: bounded public-page retrieval and text extraction."""
from __future__ import annotations

import ipaddress
import socket
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from typing import Any

MAX_BYTES = 2 * 1024 * 1024
MAX_TEXT = 40000
TIMEOUT = 12
BLOCKED_TAGS = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form"}


def validate_public_url(value: str) -> str:
    parsed = urllib.parse.urlsplit(value.strip())
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("Only http and https URLs are supported.")
    if not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("URL must contain a public host and cannot include credentials.")
    if parsed.port not in (None, 80, 443):
        raise ValueError("Only standard HTTP and HTTPS ports are allowed.")
    host = parsed.hostname.rstrip(".")
    if host.lower() in {"localhost", "localhost.localdomain"} or host.lower().endswith(".local"):
        raise ValueError("Local network hosts are not allowed.")
    try:
        address = ipaddress.ip_address(host)
        if not address.is_global:
            raise ValueError("Private, loopback, link-local and reserved IP addresses are not allowed.")
    except ValueError as exc:
        if "not allowed" in str(exc):
            raise
        try:
            resolved = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
        except OSError as dns_error:
            raise ValueError(f"Could not resolve the public host: {dns_error}") from dns_error
        addresses = {item[4][0].split("%", 1)[0] for item in resolved}
        if not addresses:
            raise ValueError("Host did not resolve to an address.")
        for raw in addresses:
            ip = ipaddress.ip_address(raw)
            if not ip.is_global:
                raise ValueError("Host resolves to a private or reserved network address.")
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path or "/", parsed.query, ""))


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_public_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _PageTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.parts: list[str] = []
        self._blocked = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        name = tag.lower()
        if name in BLOCKED_TAGS:
            self._blocked += 1
        if name == "title":
            self._in_title = True
        if name in {"p", "br", "li", "h1", "h2", "h3", "h4", "tr", "section", "article"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        name = tag.lower()
        if name == "title":
            self._in_title = False
        if name in BLOCKED_TAGS and self._blocked:
            self._blocked -= 1
        if name in {"p", "li", "h1", "h2", "h3", "h4", "tr", "section", "article"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        value = " ".join(data.split())
        if not value:
            return
        if self._in_title:
            self.title_parts.append(value)
        if not self._blocked:
            self.parts.append(value)


def _decode(body: bytes, content_type: str) -> str:
    charset = "utf-8"
    for part in content_type.split(";")[1:]:
        if "charset=" in part.lower():
            charset = part.split("=", 1)[1].strip().strip('"')[:40]
    try:
        return body.decode(charset, errors="replace")
    except LookupError:
        return body.decode("utf-8", errors="replace")


def fetch_public_page(url: str) -> dict[str, Any]:
    safe_url = validate_public_url(url)
    opener = urllib.request.build_opener(_SafeRedirectHandler())
    request = urllib.request.Request(
        safe_url,
        headers={
            "User-Agent": "NOVA-Web/0.3 (+local desktop research client)",
            "Accept": "text/html,text/plain;q=0.9",
        },
    )
    try:
        with opener.open(request, timeout=TIMEOUT) as response:
            final_url = validate_public_url(response.geturl())
            content_type = response.headers.get("Content-Type", "").lower()
            if not any(kind in content_type for kind in ("text/html", "text/plain", "application/xhtml")):
                raise ValueError(f"Unsupported page content type: {content_type or 'unknown'}")
            body = response.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise ValueError(f"Web server returned HTTP {exc.code}.") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ValueError(f"Could not retrieve the public page: {exc}") from exc
    if len(body) > MAX_BYTES:
        raise ValueError("Page exceeded the 2 MB retrieval limit.")
    raw = _decode(body, content_type)
    if "text/plain" in content_type:
        title = urllib.parse.urlparse(final_url).hostname or final_url
        text = raw
    else:
        parser = _PageTextParser()
        parser.feed(raw[:MAX_BYTES])
        title = " ".join(parser.title_parts).strip()[:300] or (urllib.parse.urlparse(final_url).hostname or final_url)
        text = "\n".join(line.strip() for line in "".join(parser.parts).splitlines() if line.strip())
    text = text[:MAX_TEXT]
    if not text:
        raise ValueError("No readable text could be extracted from the page.")
    return {
        "url": final_url,
        "title": title,
        "text": text,
        "characters": len(text),
        "truncated": len(text) >= MAX_TEXT,
        "retrieved": True,
    }
