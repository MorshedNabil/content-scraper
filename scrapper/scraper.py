"""Website scraper that extracts email addresses and phone numbers using BeautifulSoup and regex."""

from __future__ import annotations

import argparse
import html
import ipaddress
import json
import os
import re
import shutil
import socket
import sys
import time
from pathlib import Path
import urllib.parse
from collections import deque
from dataclasses import asdict, dataclass, field
from typing import Callable, Literal, Optional

import requests
from bs4 import BeautifulSoup, NavigableString, Tag

RenderJSMode = Literal["auto", "always", "never"]
DEFAULT_RENDER_JS: RenderJSMode = "auto"

DEFAULT_TIMEOUT_SECONDS = 10
DEFAULT_MAX_PAGES = 5
MAX_ALLOWED_PAGES = 25
MAX_RESPONSE_BYTES = 2 * 1024 * 1024  # 2 MB per page
MAX_REDIRECTS = 5

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

ALLOWED_CONTENT_TYPES = (
    "text/html",
    "application/xhtml+xml",
    "text/plain",
    "application/ld+json",
    "application/xml",
    "text/xml",
)

# File extensions that resemble TLDs in image/asset names (e.g. logo@2x.png)
ASSET_EXTENSION_TLDS = {
    "png", "jpg", "jpeg", "gif", "svg", "webp", "ico", "bmp", "tiff", "avif",
    "css", "js", "mjs", "cjs", "map", "woff", "woff2", "ttf", "eot", "otf",
    "mp4", "mp3", "wav", "webm", "pdf", "zip", "gz", "json", "xml", "yaml", "yml",
}

SKIP_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico", ".bmp", ".avif",
    ".css", ".js", ".mjs", ".map", ".woff", ".woff2", ".ttf", ".eot", ".otf",
    ".pdf", ".zip", ".rar", ".7z", ".tar", ".gz", ".mp3", ".mp4", ".avi",
    ".mov", ".webm", ".wav", ".exe", ".dmg", ".apk", ".csv", ".xlsx", ".docx",
}

CONTACT_PATH_HINTS = (
    "contact",
    "about",
    "support",
    "help",
    "team",
    "staff",
    "imprint",
    "impressum",
    "legal",
    "reach",
    "touch",
    "connect",
    "office",
    "location",
    "locations",
)

EMAIL_REGEX = re.compile(
    r"(?<![A-Za-z0-9._%+-])"
    r"([A-Za-z0-9](?:[A-Za-z0-9._%+-]{0,62}[A-Za-z0-9])?)"
    r"@"
    r"([A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*\.[A-Za-z]{2,24})"
    r"(?!(?:\.[A-Za-z0-9_-])|[A-Za-z0-9_%+-])"
)

PHONE_REGEX = re.compile(
    r"(?<![\w.])"
    r"(?:"
    # International prefix: +1 (555) 123-4567, +44 20 7946 0958, +880-1711-000000
    r"\+\d{1,3}(?:[\s.\-]?\(?\d{1,5}\)?){1,5}"
    r"|"
    # Parenthesized area code: (555) 123-4567 or (020) 7946 0958
    r"\(\d{2,5}\)[\s.\-]?\d{2,4}(?:[\s.\-]?\d{2,4}){1,3}"
    r"|"
    # Separator-grouped numbers: 555-123-4567 or 01711 123 456
    r"\d{2,5}[\s.\-]\d{2,5}[\s.\-]\d{2,6}(?:[\s.\-]\d{1,4})?"
    r"|"
    # Unformatted 11-digit mobile numbers (e.g. 01716666052)
    r"01[3-9]\d{8}"
    r")"
    r"(?![\w.])"
)

LABELED_PHONE_REGEX = re.compile(
    r"(?:phone|tel|telephone|mobile|cell|hotline|ফোন|মোবাইল|মুঠোফোন|টেলিফোন)"
    r"[\s:：\u0983\-]*"
    r"(\+?\d{7,15})(?!\d)",
    re.IGNORECASE,
)

BANGLA_DIGIT_TRANSLATION = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

ISO_DATE_REGEX = re.compile(r"^\d{4}[-/.]\d{1,2}[-/.]\d{1,2}$")
DMY_DATE_REGEX = re.compile(r"^\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}$")
IP_V4_REGEX = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")
VERSION_REGEX = re.compile(r"^\d+(?:\.\d+){2,}$")


@dataclass
class ContactItem:
    value: str
    sources: list[str] = field(default_factory=list)


@dataclass
class ContactRecord:
    name: str = ""
    email: str = ""
    phone: str = ""
    sources: list[str] = field(default_factory=list)


@dataclass
class PageResult:
    url: str
    status_code: Optional[int] = None
    title: str = ""
    emails: list[str] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)
    contacts: list[ContactRecord] = field(default_factory=list)
    error: str = ""


@dataclass
class ScrapeResult:
    target_url: str
    emails: list[ContactItem] = field(default_factory=list)
    phones: list[ContactItem] = field(default_factory=list)
    contacts: list[ContactRecord] = field(default_factory=list)
    pages: list[PageResult] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    duration_ms: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


class ScrapeValidationError(ValueError):
    """Raised when a target URL or parameter is invalid or blocked."""


def normalize_url(raw_url: str) -> str:
    """Normalize and validate an HTTP/HTTPS URL."""
    url = (raw_url or "").strip()
    if not url:
        raise ScrapeValidationError("Please provide a website URL.")

    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url):
        url = f"https://{url}"

    parsed = urllib.parse.urlsplit(url)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise ScrapeValidationError("Only http:// and https:// URLs are supported.")
    if not parsed.hostname:
        raise ScrapeValidationError("Invalid URL: missing hostname.")

    path = parsed.path or "/"
    return urllib.parse.urlunsplit((scheme, parsed.netloc, path, parsed.query, ""))


def _is_disallowed_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_public_host(hostname: str) -> None:
    """Block localhost and private/reserved IPs to avoid SSRF."""
    host = hostname.strip().lower().rstrip(".")
    if not host or host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        raise ScrapeValidationError(f"Blocked non-public host: {hostname}")

    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None

    if ip is not None:
        if _is_disallowed_ip(ip):
            raise ScrapeValidationError(f"Blocked non-public IP address: {hostname}")
        return

    try:
        addr_infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise ScrapeValidationError(f"Could not resolve hostname '{hostname}': {exc}") from exc

    if not addr_infos:
        raise ScrapeValidationError(f"Could not resolve hostname '{hostname}'.")

    for info in addr_infos:
        resolved_str = info[4][0].split("%", 1)[0]
        try:
            resolved_ip = ipaddress.ip_address(resolved_str)
        except ValueError:
            continue
        if _is_disallowed_ip(resolved_ip):
            raise ScrapeValidationError(
                f"Blocked target '{hostname}' resolving to non-public IP {resolved_str}."
            )


def is_valid_email(email: str) -> bool:
    """Validate an email candidate and reject asset filename false positives."""
    candidate = email.strip()
    if not candidate or len(candidate) > 254 or "@" not in candidate:
        return False

    local, domain = candidate.rsplit("@", 1)
    if not local or not domain or len(local) > 64:
        return False
    if ".." in local or ".." in domain:
        return False
    if local.startswith(".") or local.endswith("."):
        return False

    tld = domain.rsplit(".", 1)[-1].lower()
    if tld in ASSET_EXTENSION_TLDS:
        return False

    return EMAIL_REGEX.fullmatch(candidate) is not None


def extract_emails(text: str) -> list[str]:
    """Extract and deduplicate valid email addresses from text using regex."""
    decoded = html.unescape(text)
    seen: set[str] = set()
    results: list[str] = []

    for match in EMAIL_REGEX.finditer(decoded):
        email = match.group(0).strip(".,;:!?\"'<>()[]{}").lower()
        if email not in seen and is_valid_email(email):
            seen.add(email)
            results.append(email)

    return results


def _normalize_unicode_digits(text: str) -> str:
    return text.translate(BANGLA_DIGIT_TRANSLATION)


def _phone_digits(phone: str) -> str:
    return re.sub(r"\D", "", _normalize_unicode_digits(phone))


def is_valid_phone(raw_phone: str, from_tel_link: bool = False) -> bool:
    """Check whether a candidate string represents a valid phone number."""
    candidate = " ".join(raw_phone.strip().split())
    if not candidate:
        return False

    if not from_tel_link:
        if (
            ISO_DATE_REGEX.match(candidate)
            or DMY_DATE_REGEX.match(candidate)
            or IP_V4_REGEX.match(candidate)
            or VERSION_REGEX.match(candidate)
        ):
            return False

        # Reject plain dot-separated numbers (common in version numbers and IDs)
        if "." in candidate and "-" not in candidate and " " not in candidate and "(" not in candidate:
            if not candidate.startswith("+"):
                return False

    digits = _phone_digits(candidate)
    if not (7 <= len(digits) <= 15):
        return False

    # Reject repeated single-digit placeholders such as 0000000
    if len(set(digits)) == 1:
        return False

    return True


def _normalize_phone_display(raw_phone: str) -> str:
    cleaned = html.unescape(raw_phone).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip(".,;:!?\"'<>")


def extract_phones(text: str, extra_tel_links: Optional[list[str]] = None) -> list[str]:
    """Extract and deduplicate phone numbers from tel: links and text using regex."""
    decoded = _normalize_unicode_digits(html.unescape(text))
    by_digits: dict[str, str] = {}

    def register(raw_val: str, from_tel_link: bool) -> None:
        cleaned = _normalize_phone_display(_normalize_unicode_digits(raw_val))
        if not is_valid_phone(cleaned, from_tel_link=from_tel_link):
            return
        digits = _phone_digits(cleaned)
        if digits not in by_digits:
            by_digits[digits] = cleaned
        elif cleaned.startswith("+") and not by_digits[digits].startswith("+"):
            by_digits[digits] = cleaned

    for tel in extra_tel_links or []:
        register(tel, from_tel_link=True)

    for match in PHONE_REGEX.finditer(decoded):
        register(match.group(0), from_tel_link=False)

    for match in LABELED_PHONE_REGEX.finditer(decoded):
        register(match.group(1), from_tel_link=False)

    return list(by_digits.values())


GENERIC_NON_NAMES = {
    "email", "e-mail", "mail", "phone", "tel", "telephone", "mobile", "cell",
    "fax", "office", "address", "location", "locations", "website", "web",
    "contact", "contact us", "get in touch", "reach us", "support", "help",
    "about", "about us", "home", "menu", "navigation", "follow us", "connect",
    "read more", "learn more", "view profile", "profile", "details", "linkedin",
    "twitter", "x", "github", "facebook", "instagram", "youtube", "send email",
    "call us", "faculty", "staff", "team", "directory", "people", "n/a",
    "মুঠোফোন", "মোবাইল", "ফোন", "টেলিফোন", "ইমেইল", "ই-মেইল",
    "ঠিকানা", "পদবি", "কক্ষ", "তথ্য", "যোগদানের তারিখ", "জন্ম তারিখ",
    "শিক্ষাগত যোগ্যতা", "joining date", "date of birth", "designation",
    "qualification", "serial", "sl", "photo",
}

NON_NAME_PREFIXES = (
    "office:", "phone:", "tel:", "telephone:", "fax:", "email:", "e-mail:",
    "mail:", "address:", "room:", "building:", "dept:", "department:",
    "location:", "hours:", "website:", "http://", "https://",
    "মুঠোফোন", "মোবাইল", "ফোন", "টেলিফোন", "ইমেইল", "ই-মেইল",
)

STOP_CONTAINER_TAGS = {
    "body", "html", "[document]", "main", "nav",
    "thead", "tfoot",
}

NAME_CLASS_REGEX = re.compile(
    r"(?:^|[-_\s])(?:full|person|member|faculty|staff|contact|author|profile|user)?[-_]?name(?:$|[-_\s])",
    re.IGNORECASE,
)


def _clean_candidate_name(raw_text: str) -> str:
    cleaned = " ".join((raw_text or "").split())
    return cleaned.strip(" \t\r\n|,-:;•·\u0983।")


def _is_plausible_name(raw_text: str) -> bool:
    cleaned = _clean_candidate_name(raw_text)
    if not (2 <= len(cleaned) <= 80):
        return False

    words = cleaned.split()
    if not (1 <= len(words) <= 7):
        return False

    if not any(ch.isalpha() for ch in cleaned):
        return False

    lowered = cleaned.lower()
    if "@" in cleaned or lowered in GENERIC_NON_NAMES:
        return False

    if any(lowered.startswith(prefix) for prefix in NON_NAME_PREFIXES):
        return False

    if is_valid_phone(cleaned, from_tel_link=False):
        return False

    if sum(ch.isdigit() for ch in cleaned) > 2:
        return False

    return True


def _emails_in_tag(tag: Tag) -> list[str]:
    mailto_vals: list[str] = []
    for anchor in tag.find_all("a", href=True):
        href = (anchor.get("href") or "").strip()
        if href.lower().startswith("mailto:"):
            raw_mail = urllib.parse.unquote(href[7:].split("?", 1)[0]).strip()
            if raw_mail:
                mailto_vals.append(raw_mail)
    for attr_name in ("data-email", "data-mail"):
        for sub in tag.find_all(attrs={attr_name: True}):
            val = (sub.get(attr_name) or "").strip()
            if val:
                mailto_vals.append(val)
    corpus = "\n".join(mailto_vals + [tag.get_text(" ", strip=True)])
    return extract_emails(corpus)


def _phones_in_tag(tag: Tag) -> list[str]:
    tel_vals: list[str] = []
    for anchor in tag.find_all("a", href=True):
        href = (anchor.get("href") or "").strip()
        if href.lower().startswith("tel:"):
            raw_tel = urllib.parse.unquote(href[4:].split("?", 1)[0]).strip()
            if raw_tel:
                tel_vals.append(raw_tel)
    return extract_phones(tag.get_text(" ", strip=True), extra_tel_links=tel_vals)


def _find_table_name_column_index(tr_tag: Tag) -> Optional[int]:
    """Return the column index of a 'Name' header in the enclosing table, if present."""
    table = tr_tag.find_parent("table")
    if not isinstance(table, Tag):
        return None
    header_row = None
    thead = table.find("thead")
    if isinstance(thead, Tag):
        header_row = thead.find("tr")
    if header_row is None:
        first_row = table.find("tr")
        if isinstance(first_row, Tag) and first_row is not tr_tag and first_row.find("th"):
            header_row = first_row
    if not isinstance(header_row, Tag):
        return None

    for idx, cell in enumerate(header_row.find_all(["th", "td"], recursive=False)):
        header_text = _clean_candidate_name(cell.get_text(" ", strip=True)).lower()
        if header_text in ("name", "full name", "teacher name", "faculty name", "নাম"):
            return idx
    return None


def _extract_name_from_container(container: Tag, email: str) -> str:
    # 0. For table rows, check the explicit 'Name' column or preceding cells first
    if container.name == "tr":
        cells = container.find_all(["th", "td"], recursive=False)
        name_col_idx = _find_table_name_column_index(container)
        if name_col_idx is not None and 0 <= name_col_idx < len(cells):
            cand = _clean_candidate_name(cells[name_col_idx].get_text(" ", strip=True))
            if _is_plausible_name(cand):
                return cand
        for cell in cells:
            cell_text = cell.get_text(" ", strip=True)
            if email in cell_text.lower():
                break
            cand = _clean_candidate_name(cell_text)
            if _is_plausible_name(cand):
                return cand

    # 0b. Key-value nested table rows (e.g. <tr><td>নাম</td><td>...</td></tr>)
    for row in container.find_all("tr"):
        cells = row.find_all(["th", "td"], recursive=False)
        if len(cells) >= 2:
            label = _clean_candidate_name(cells[0].get_text(" ", strip=True)).lower()
            if label in ("name", "full name", "teacher name", "faculty name", "নাম"):
                cand = _clean_candidate_name(cells[1].get_text(" ", strip=True))
                if _is_plausible_name(cand):
                    return cand

    # 1. Explicit schema.org itemprop="name"
    for el in container.find_all(attrs={"itemprop": "name"}):
        cand = _clean_candidate_name(el.get_text(" ", strip=True))
        if _is_plausible_name(cand):
            return cand

    # 2. Headings (h1-h6)
    for heading in container.find_all(["h1", "h2", "h3", "h4", "h5", "h6"]):
        cand = _clean_candidate_name(heading.get_text(" ", strip=True))
        if _is_plausible_name(cand):
            return cand

    # 3. Elements with name-like class or id
    for el in container.find_all(True):
        cls_str = " ".join(el.get("class") or [])
        el_id = el.get("id") or ""
        if NAME_CLASS_REGEX.search(cls_str) or NAME_CLASS_REGEX.search(el_id):
            cand = _clean_candidate_name(el.get_text(" ", strip=True))
            if _is_plausible_name(cand):
                return cand

    # 4. Bold / strong / definition term tags
    for el in container.find_all(["strong", "b", "dt"]):
        cand = _clean_candidate_name(el.get_text(" ", strip=True))
        if _is_plausible_name(cand):
            return cand

    # 5. Table row cells before the email
    if container.name == "tr":
        for cell in container.find_all(["th", "td"], recursive=False):
            cell_text = cell.get_text(" ", strip=True)
            if email in cell_text.lower():
                break
            cand = _clean_candidate_name(cell_text)
            if _is_plausible_name(cand):
                return cand

    # 6. Non-mailto/tel anchors with visible text
    for anchor in container.find_all("a", href=True):
        href_lower = (anchor.get("href") or "").strip().lower()
        if href_lower.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        if anchor.get("aria-hidden") == "true":
            continue
        cand = _clean_candidate_name(anchor.get_text(" ", strip=True))
        if _is_plausible_name(cand):
            return cand

    # 7. Preceding text line before the email inside tight containers
    lines = [
        _clean_candidate_name(line)
        for line in container.get_text("\n", strip=True).splitlines()
    ]
    lines = [line for line in lines if line]
    email_idx = next(
        (idx for idx, line in enumerate(lines) if email in line.lower()),
        len(lines),
    )
    for line in reversed(lines[:email_idx]):
        if _is_plausible_name(line):
            return line

    return ""


def _extract_ld_json_records(ld_json_parts: list[str]) -> dict[str, ContactRecord]:
    """Extract structured (name, email, phone) records from JSON-LD blocks."""
    records: dict[str, ContactRecord] = {}

    def walk(node: object) -> None:
        if isinstance(node, list):
            for item in node:
                walk(item)
            return
        if not isinstance(node, dict):
            return

        raw_email = node.get("email")
        emails_here: list[str] = []
        if isinstance(raw_email, str):
            emails_here = extract_emails(raw_email)
        elif isinstance(raw_email, list):
            for entry in raw_email:
                if isinstance(entry, str):
                    emails_here.extend(extract_emails(entry))

        if emails_here:
            raw_name = node.get("name")
            name = _clean_candidate_name(raw_name) if isinstance(raw_name, str) else ""
            if name and not _is_plausible_name(name):
                name = ""

            raw_tel = node.get("telephone") or node.get("phone")
            phones_here: list[str] = []
            if isinstance(raw_tel, str):
                phones_here = extract_phones(raw_tel, extra_tel_links=[raw_tel])
            elif isinstance(raw_tel, list):
                tel_strs = [t for t in raw_tel if isinstance(t, str)]
                phones_here = extract_phones(" ".join(tel_strs), extra_tel_links=tel_strs)
            phone = ", ".join(phones_here)

            for em in emails_here:
                existing = records.get(em)
                if existing is None:
                    records[em] = ContactRecord(name=name, email=em, phone=phone)
                else:
                    if not existing.name and name:
                        existing.name = name
                    if not existing.phone and phone:
                        existing.phone = phone

        for val in node.values():
            if isinstance(val, (dict, list)):
                walk(val)

    for raw_json in ld_json_parts:
        try:
            parsed = json.loads(raw_json)
        except (ValueError, TypeError):
            continue
        walk(parsed)

    return records


def _extract_dom_contact_records(
    soup: BeautifulSoup,
    ld_records: dict[str, ContactRecord],
    page_url: str,
) -> list[ContactRecord]:
    """Associate each email on a page with its corresponding name and phone number."""
    email_occurrences: list[tuple[str, Tag]] = []

    for anchor in soup.find_all("a", href=True):
        href = (anchor.get("href") or "").strip()
        if href.lower().startswith("mailto:"):
            raw_mail = urllib.parse.unquote(href[7:].split("?", 1)[0]).strip()
            for em in extract_emails(raw_mail):
                email_occurrences.append((em, anchor))

    for attr_name in ("data-email", "data-mail"):
        for tag in soup.find_all(attrs={attr_name: True}):
            val = (tag.get(attr_name) or "").strip()
            for em in extract_emails(val):
                email_occurrences.append((em, tag))

    search_root = soup.body or soup
    for text_node in search_root.find_all(string=True):
        if not isinstance(text_node, NavigableString):
            continue
        parent = text_node.parent
        if not isinstance(parent, Tag):
            continue
        for em in extract_emails(str(text_node)):
            email_occurrences.append((em, parent))

    records_by_email: dict[str, ContactRecord] = {}

    for em, start_tag in email_occurrences:
        chain: list[Tag] = []
        cur: Optional[Tag] = start_tag
        while isinstance(cur, Tag):
            if cur.name in STOP_CONTAINER_TAGS:
                break
            cur_text = cur.get_text(" ", strip=True)
            is_row_or_article = cur.name in ("tr", "article")
            max_len = 4000 if is_row_or_article else 2500
            if len(cur_text) > max_len:
                break
            if len(_emails_in_tag(cur)) <= 1:
                chain.append(cur)
            elif is_row_or_article:
                chain.append(cur)
                break
            elif cur.find_parent(["tr", "article"]) is None:
                break
            cur = cur.parent if isinstance(cur.parent, Tag) else None

        name_candidates = list(chain)
        tr_index = next((i for i, tag in enumerate(name_candidates) if tag.name == "tr"), None)
        if tr_index is not None and tr_index > 0:
            # Prefer the full table row over an inner <td> cell (e.g. a Details column)
            name_candidates.insert(0, name_candidates.pop(tr_index))

        name = ""
        for candidate_container in name_candidates:
            name = _extract_name_from_container(candidate_container, em)
            if name:
                break

        phones_found: list[str] = []
        for candidate_container in chain:
            phones_found = _phones_in_tag(candidate_container)
            if phones_found:
                break
        phone = ", ".join(phones_found)

        ld_match = ld_records.get(em)
        if ld_match is not None:
            if not name and ld_match.name:
                name = ld_match.name
            if not phone and ld_match.phone:
                phone = ld_match.phone

        existing = records_by_email.get(em)
        if existing is None:
            records_by_email[em] = ContactRecord(
                name=name,
                email=em,
                phone=phone,
                sources=[page_url],
            )
        else:
            if not existing.name and name:
                existing.name = name
            if not existing.phone and phone:
                existing.phone = phone

    for em, ld_rec in ld_records.items():
        if em not in records_by_email:
            records_by_email[em] = ContactRecord(
                name=ld_rec.name,
                email=em,
                phone=ld_rec.phone,
                sources=[page_url],
            )

    return list(records_by_email.values())


def _extract_page_data(
    html_content: str,
    base_url: str,
) -> tuple[str, list[str], list[str], list[ContactRecord], list[str]]:
    """Parse HTML with BeautifulSoup and return (title, emails, phones, contacts, links)."""
    soup = BeautifulSoup(html_content, "html.parser")

    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    title = " ".join(title.split())

    mailto_values: list[str] = []
    tel_values: list[str] = []
    raw_links: list[str] = []

    for anchor in soup.find_all("a", href=True):
        href = (anchor.get("href") or "").strip()
        if not href:
            continue
        href_lower = href.lower()
        if href_lower.startswith("mailto:"):
            raw_mail = urllib.parse.unquote(href[7:].split("?", 1)[0]).strip()
            if raw_mail:
                mailto_values.append(raw_mail)
        elif href_lower.startswith("tel:"):
            raw_tel = urllib.parse.unquote(href[4:].split("?", 1)[0]).strip()
            if raw_tel:
                tel_values.append(raw_tel)
        elif not href_lower.startswith(("javascript:", "data:", "#")):
            raw_links.append(href)

    for attr_name in ("data-email", "data-mail"):
        for tag in soup.find_all(attrs={attr_name: True}):
            val = (tag.get(attr_name) or "").strip()
            if val:
                mailto_values.append(val)

    # Preserve JSON-LD structured contact info before stripping script tags
    ld_json_parts: list[str] = []
    for script_tag in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        script_text = script_tag.get_text(" ", strip=True)
        if script_text:
            ld_json_parts.append(script_text)

    for hidden_tag in soup(["script", "style", "noscript", "template", "svg"]):
        hidden_tag.decompose()

    visible_text = soup.get_text(" ", strip=True)

    email_corpus = "\n".join(mailto_values + [visible_text, " ".join(ld_json_parts)])
    emails = extract_emails(email_corpus)

    phone_corpus = "\n".join([visible_text, " ".join(ld_json_parts)])
    phones = extract_phones(phone_corpus, extra_tel_links=tel_values)

    ld_records = _extract_ld_json_records(ld_json_parts)
    contacts = _extract_dom_contact_records(soup, ld_records, base_url)

    base_parsed = urllib.parse.urlsplit(base_url)
    base_host = (base_parsed.hostname or "").lower()
    base_domain = base_host[4:] if base_host.startswith("www.") else base_host

    same_domain_links: list[str] = []
    seen_links: set[str] = set()

    for raw_href in raw_links:
        resolved = urllib.parse.urljoin(base_url, raw_href)
        parsed = urllib.parse.urlsplit(resolved)
        if parsed.scheme.lower() not in ("http", "https"):
            continue

        link_host = (parsed.hostname or "").lower()
        link_domain = link_host[4:] if link_host.startswith("www.") else link_host
        if link_domain != base_domain:
            continue

        path_lower = parsed.path.lower()
        if any(path_lower.endswith(ext) for ext in SKIP_EXTENSIONS):
            continue

        clean_link = urllib.parse.urlunsplit(
            (parsed.scheme.lower(), parsed.netloc, parsed.path or "/", parsed.query, "")
        )
        if clean_link not in seen_links:
            seen_links.add(clean_link)
            same_domain_links.append(clean_link)

    return title, emails, phones, contacts, same_domain_links


def extract_contacts_from_html(
    html_content: str,
    base_url: str,
) -> tuple[str, list[str], list[str], list[str]]:
    """Parse HTML with BeautifulSoup and extract (title, emails, phones, same_domain_links)."""
    title, emails, phones, _, same_domain_links = _extract_page_data(html_content, base_url)
    return title, emails, phones, same_domain_links


def extract_contact_records_from_html(
    html_content: str,
    base_url: str,
) -> list[ContactRecord]:
    """Parse HTML with BeautifulSoup and extract paired (name, email, phone) records."""
    _, _, _, contacts, _ = _extract_page_data(html_content, base_url)
    return contacts


def fetch_html(
    url: str,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
    check_public_host: bool = True,
    session: Optional[requests.Session] = None,
) -> tuple[str, int, str]:
    """Fetch an HTML/text page safely using requests, validating each redirect hop."""
    client = session or requests.Session()
    current_url = url
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }

    for _ in range(MAX_REDIRECTS + 1):
        parsed = urllib.parse.urlsplit(current_url)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
            raise ScrapeValidationError(f"Invalid URL: {current_url}")

        if check_public_host:
            validate_public_host(parsed.hostname)

        resp = client.get(
            current_url,
            headers=headers,
            timeout=timeout,
            allow_redirects=False,
            stream=True,
        )

        if resp.status_code in (301, 302, 303, 307, 308):
            location = resp.headers.get("Location")
            resp.close()
            if not location:
                raise ValueError(f"HTTP {resp.status_code} redirect without Location header.")
            current_url = urllib.parse.urljoin(current_url, location)
            continue

        if resp.status_code >= 400:
            reason = resp.reason or "Error"
            resp.close()
            raise ValueError(f"HTTP {resp.status_code}: {reason}")

        content_type = resp.headers.get("Content-Type", "")
        mime_type = content_type.split(";", 1)[0].strip().lower()
        if mime_type and mime_type not in ALLOWED_CONTENT_TYPES:
            resp.close()
            raise ValueError(f"Unsupported content type: {mime_type}")

        chunks: list[bytes] = []
        total_bytes = 0
        for chunk in resp.iter_content(chunk_size=16384):
            if not chunk:
                continue
            remaining = MAX_RESPONSE_BYTES - total_bytes
            if remaining <= 0:
                break
            chunks.append(chunk[:remaining])
            total_bytes += len(chunks[-1])

        raw_bytes = b"".join(chunks)
        encoding = resp.encoding or resp.apparent_encoding or "utf-8"
        resp.close()

        try:
            text = raw_bytes.decode(encoding, errors="replace")
        except LookupError:
            text = raw_bytes.decode("utf-8", errors="replace")

        return current_url, resp.status_code, text

    raise ValueError(f"Too many redirects (more than {MAX_REDIRECTS}).")


SPA_MARKER_REGEX = re.compile(
    r'id=["\'](?:root|app|__next|__nuxt)["\']|<script[^>]+type=["\']module["\']',
    re.IGNORECASE,
)


def looks_like_spa_shell(html_content: str) -> bool:
    """Heuristically detect an unrendered client-side SPA shell (e.g. React/Vite)."""
    if not html_content:
        return False

    soup = BeautifulSoup(html_content, "html.parser")
    has_script = soup.find("script") is not None
    for hidden_tag in soup(["script", "style", "noscript", "template", "svg"]):
        hidden_tag.decompose()

    visible_text = soup.get_text(" ", strip=True)
    if len(visible_text) >= 250:
        return False

    return bool(SPA_MARKER_REGEX.search(html_content)) or (has_script and len(visible_text) < 120)


class _PlaywrightRenderer:
    """Lazily launches headless Chromium via Playwright for rendering JS/SPA pages."""

    def __init__(self, check_public_host: bool = True) -> None:
        self.check_public_host = check_public_host
        self._pw = None
        self._browser = None
        self._validated_hosts: set[str] = set()

    def _configure_nodejs_path(self) -> None:
        if os.environ.get("PLAYWRIGHT_NODEJS_PATH"):
            return
        try:
            import playwright
        except ImportError:
            return
        driver_dir = Path(playwright.__file__).resolve().parent / "driver"
        bundled = driver_dir / ("node.exe" if sys.platform == "win32" else "node")
        if bundled.is_file():
            return

        node_exe = shutil.which("node")
        if not node_exe and sys.platform == "win32":
            for candidate in (
                r"C:\Program Files\nodejs\node.exe",
                r"C:\Program Files (x86)\nodejs\node.exe",
            ):
                if Path(candidate).is_file():
                    node_exe = candidate
                    break
        if node_exe:
            os.environ["PLAYWRIGHT_NODEJS_PATH"] = node_exe

    def _ensure_browser(self) -> None:
        if self._browser is not None:
            return
        self._configure_nodejs_path()
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise RuntimeError(
                "Playwright is not installed. Run: pip install playwright && python -m playwright install chromium"
            ) from exc

        self._pw = sync_playwright().start()
        launch_errors: list[str] = []
        for launch_kwargs in (
            {"headless": True},
            {"headless": True, "channel": "chrome"},
            {"headless": True, "channel": "msedge"},
        ):
            try:
                self._browser = self._pw.chromium.launch(**launch_kwargs)
                return
            except Exception as exc:
                launch_errors.append(str(exc))

        self.close()
        raise RuntimeError(
            f"Failed to launch Chromium via Playwright ({launch_errors[0]}). "
            "If browsers are not installed, run: python -m playwright install chromium"
        )

    def _validate_host_cached(self, hostname: str) -> None:
        if not self.check_public_host:
            return
        host_key = hostname.strip().lower()
        if host_key in self._validated_hosts:
            return
        validate_public_host(host_key)
        self._validated_hosts.add(host_key)

    def fetch(self, url: str, timeout: int = DEFAULT_TIMEOUT_SECONDS) -> tuple[str, int, str]:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
            raise ScrapeValidationError(f"Invalid URL: {url}")
        self._validate_host_cached(parsed.hostname)

        self._ensure_browser()
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

        timeout_ms = max(1000, int(timeout) * 1000)
        context = self._browser.new_context(user_agent=USER_AGENT)
        page = context.new_page()
        blocked_error: list[str] = []

        if self.check_public_host:
            def handle_route(route) -> None:
                req = route.request
                req_parsed = urllib.parse.urlsplit(req.url)
                scheme = req_parsed.scheme.lower()
                if scheme in ("http", "https") and req_parsed.hostname:
                    try:
                        self._validate_host_cached(req_parsed.hostname)
                    except ScrapeValidationError as exc:
                        if req.is_navigation_request():
                            blocked_error.append(str(exc))
                        route.abort()
                        return
                elif scheme not in ("data", "blob", "about"):
                    route.abort()
                    return
                route.continue_()

            page.route("**/*", handle_route)

        try:
            response = page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            if blocked_error:
                raise ScrapeValidationError(blocked_error[0])

            try:
                page.wait_for_load_state("networkidle", timeout=min(timeout_ms, 8000))
            except PlaywrightTimeoutError:
                pass

            body_text_len = page.evaluate(
                "() => (document.body && document.body.innerText ? document.body.innerText.trim().length : 0)"
            )
            if body_text_len < 50:
                page.wait_for_timeout(500)

            final_url = page.url or url
            final_parsed = urllib.parse.urlsplit(final_url)
            if self.check_public_host and final_parsed.hostname:
                self._validate_host_cached(final_parsed.hostname)

            status_code = response.status if response is not None else 200
            if status_code >= 400:
                raise ValueError(f"HTTP {status_code}")

            rendered_html = page.content()
            return final_url, status_code, rendered_html
        finally:
            page.close()
            context.close()

    def close(self) -> None:
        if self._browser is not None:
            try:
                self._browser.close()
            finally:
                self._browser = None
        if self._pw is not None:
            try:
                self._pw.stop()
            finally:
                self._pw = None


def fetch_html_with_playwright(
    url: str,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
    check_public_host: bool = True,
) -> tuple[str, int, str]:
    """Render a web page in headless Chromium via Playwright and return (final_url, status, html)."""
    renderer = _PlaywrightRenderer(check_public_host=check_public_host)
    try:
        return renderer.fetch(url, timeout=timeout)
    finally:
        renderer.close()


def _link_priority(url: str) -> tuple[int, int]:
    """Rank contact-related URLs ahead of general pages."""
    path = urllib.parse.urlsplit(url).path.lower()
    is_contact = any(hint in path for hint in CONTACT_PATH_HINTS)
    depth = len([seg for seg in path.split("/") if seg])
    return (0 if is_contact else 1, depth)


FetcherFn = Callable[[str, int], tuple[str, int, str]]


def scrape_website(
    raw_url: str,
    max_pages: int = DEFAULT_MAX_PAGES,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
    fetcher: Optional[FetcherFn] = None,
    check_public_host: bool = True,
    render_js: RenderJSMode = DEFAULT_RENDER_JS,
    js_fetcher: Optional[FetcherFn] = None,
) -> ScrapeResult:
    """Crawl a website (up to max_pages on the same domain) and extract emails & phones.

    render_js controls headless browser rendering via Playwright:
      - "auto" (default): uses requests first and falls back to Playwright if an SPA shell is detected.
      - "always": always renders pages with Playwright.
      - "never": uses requests only.
    """
    if render_js not in ("auto", "always", "never"):
        raise ScrapeValidationError(
            f"Invalid render_js mode '{render_js}'. Choose from: auto, always, never."
        )

    started = time.monotonic()
    start_url = normalize_url(raw_url)
    clamped_max_pages = max(1, min(int(max_pages), MAX_ALLOWED_PAGES))

    if check_public_host and fetcher is None and js_fetcher is None:
        parsed_start = urllib.parse.urlsplit(start_url)
        validate_public_host(parsed_start.hostname or "")

    session = requests.Session() if fetcher is None else None
    renderer = (
        _PlaywrightRenderer(check_public_host=check_public_host)
        if js_fetcher is None and render_js in ("auto", "always")
        else None
    )

    http_fetch_fn: FetcherFn = fetcher or (
        lambda u, t: fetch_html(
            u, timeout=t, check_public_host=check_public_host, session=session
        )
    )
    playwright_fetch_fn: Optional[FetcherFn] = js_fetcher or (
        (lambda u, t: renderer.fetch(u, timeout=t)) if renderer is not None else None
    )

    queue: deque[str] = deque([start_url])
    queued_or_visited: set[str] = {start_url}

    email_sources: dict[str, list[str]] = {}
    phone_sources: dict[str, list[str]] = {}
    phone_by_digits: dict[str, str] = {}
    contacts_by_email: dict[str, ContactRecord] = {}
    pages: list[PageResult] = []
    errors: list[str] = []

    try:
        while queue and len(pages) < clamped_max_pages:
            url = queue.popleft()
            page_res = PageResult(url=url)

            try:
                if render_js == "always" and playwright_fetch_fn is not None:
                    final_url, status_code, body = playwright_fetch_fn(url, timeout)
                else:
                    final_url, status_code, body = http_fetch_fn(url, timeout)
                    if (
                        render_js == "auto"
                        and playwright_fetch_fn is not None
                        and looks_like_spa_shell(body)
                    ):
                        final_url, status_code, body = playwright_fetch_fn(final_url, timeout)

                queued_or_visited.add(final_url)
                page_res.url = final_url
                page_res.status_code = status_code

                title, page_emails, page_phones, page_contacts, discovered_links = (
                    _extract_page_data(body, final_url)
                )
                page_res.title = title
                page_res.emails = page_emails
                page_res.phones = page_phones
                page_res.contacts = page_contacts

                for rec in page_contacts:
                    existing = contacts_by_email.get(rec.email)
                    if existing is None:
                        contacts_by_email[rec.email] = ContactRecord(
                            name=rec.name,
                            email=rec.email,
                            phone=rec.phone,
                            sources=[final_url],
                        )
                    else:
                        if not existing.name and rec.name:
                            existing.name = rec.name
                        if not existing.phone and rec.phone:
                            existing.phone = rec.phone
                        if final_url not in existing.sources:
                            existing.sources.append(final_url)

                for email in page_emails:
                    sources = email_sources.setdefault(email, [])
                    if final_url not in sources:
                        sources.append(final_url)
                    if email not in contacts_by_email:
                        contacts_by_email[email] = ContactRecord(
                            email=email,
                            sources=[final_url],
                        )

                for phone in page_phones:
                    digits = _phone_digits(phone)
                    canonical_display = phone_by_digits.get(digits)
                    if canonical_display is None:
                        phone_by_digits[digits] = phone
                        canonical_display = phone
                    elif phone.startswith("+") and not canonical_display.startswith("+"):
                        old_sources = phone_sources.pop(canonical_display, [])
                        phone_by_digits[digits] = phone
                        canonical_display = phone
                        phone_sources[canonical_display] = old_sources

                    sources = phone_sources.setdefault(canonical_display, [])
                    if final_url not in sources:
                        sources.append(final_url)

                new_links = [
                    link for link in discovered_links if link not in queued_or_visited
                ]
                priority_links = sorted(
                    [link for link in new_links if _link_priority(link)[0] == 0],
                    key=_link_priority,
                )
                other_links = sorted(
                    [link for link in new_links if _link_priority(link)[0] != 0],
                    key=_link_priority,
                )

                for link in reversed(priority_links):
                    if len(queued_or_visited) >= clamped_max_pages * 4:
                        break
                    queued_or_visited.add(link)
                    queue.appendleft(link)

                for link in other_links:
                    if len(queued_or_visited) >= clamped_max_pages * 4:
                        break
                    queued_or_visited.add(link)
                    queue.append(link)

            except Exception as exc:
                page_res.error = str(exc)
                errors.append(f"{url}: {exc}")

            pages.append(page_res)
    finally:
        if session is not None:
            session.close()
        if renderer is not None:
            renderer.close()

    emails_out = [
        ContactItem(value=email, sources=srcs)
        for email, srcs in sorted(email_sources.items(), key=lambda kv: kv[0])
    ]
    phones_out = [
        ContactItem(value=phone, sources=srcs)
        for phone, srcs in phone_sources.items()
    ]

    paired_phone_digits: set[str] = set()
    for rec in contacts_by_email.values():
        if rec.phone:
            for part in rec.phone.split(","):
                d = _phone_digits(part)
                if d:
                    paired_phone_digits.add(d)

    contacts_out = list(contacts_by_email.values())
    unmatched_phones = [
        p for p in phones_out if _phone_digits(p.value) not in paired_phone_digits
    ]

    # If a page has a single email contact without a phone and a single unmatched phone
    # on that same page (e.g. separate layout columns), pair them into one row.
    still_unmatched: list[ContactItem] = []
    for phone_item in unmatched_phones:
        paired = False
        for src_url in phone_item.sources:
            candidates = [
                c for c in contacts_out
                if src_url in c.sources and not c.phone
            ]
            same_page_phones = [
                p for p in unmatched_phones if src_url in p.sources
            ]
            if len(candidates) == 1 and len(same_page_phones) == 1:
                candidates[0].phone = phone_item.value
                paired_phone_digits.add(_phone_digits(phone_item.value))
                paired = True
                break
        if not paired:
            still_unmatched.append(phone_item)

    for phone_item in still_unmatched:
        contacts_out.append(
            ContactRecord(
                name="",
                email="",
                phone=phone_item.value,
                sources=list(phone_item.sources),
            )
        )

    duration_ms = int((time.monotonic() - started) * 1000)
    return ScrapeResult(
        target_url=start_url,
        emails=emails_out,
        phones=phones_out,
        contacts=contacts_out,
        pages=pages,
        errors=errors,
        duration_ms=duration_ms,
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Scrape email addresses and phone numbers from a website."
    )
    parser.add_argument("url", help="Website URL to scrape (e.g. https://example.com)")
    parser.add_argument(
        "--max-pages",
        type=int,
        default=DEFAULT_MAX_PAGES,
        help=f"Maximum same-domain pages to crawl (1-{MAX_ALLOWED_PAGES}, default {DEFAULT_MAX_PAGES})",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT_SECONDS,
        help=f"HTTP request timeout in seconds (default {DEFAULT_TIMEOUT_SECONDS})",
    )
    parser.add_argument(
        "--render-js",
        choices=("auto", "always", "never"),
        default=DEFAULT_RENDER_JS,
        help="Playwright JS rendering mode for SPAs (auto, always, never; default auto)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Output full result as JSON",
    )
    args = parser.parse_args()

    result = scrape_website(
        args.url,
        max_pages=args.max_pages,
        timeout=args.timeout,
        render_js=args.render_js,
    )

    if args.as_json:
        print(json.dumps(result.to_dict(), indent=2))
        return

    print(f"Target: {result.target_url}")
    print(f"Pages crawled: {len(result.pages)} ({result.duration_ms} ms)")
    print(f"\nContacts ({len(result.contacts)}):")
    if result.contacts:
        for contact in result.contacts:
            name = contact.name or "N/A"
            email = contact.email or "N/A"
            phone = contact.phone or "N/A"
            print(f"  - Name: {name} | Email: {email} | Phone: {phone}")
    else:
        print("  (none found)")
    if result.errors:
        print(f"\nWarnings/Errors ({len(result.errors)}):")
        for err in result.errors:
            print(f"  ! {err}")


if __name__ == "__main__":
    main()
