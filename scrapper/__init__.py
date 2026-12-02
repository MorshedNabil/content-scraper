"""Website contact scraper package using BeautifulSoup and regex."""

from .scraper import (
    ContactItem,
    PageResult,
    ScrapeResult,
    ScrapeValidationError,
    extract_contacts_from_html,
    extract_emails,
    extract_phones,
    fetch_html,
    fetch_html_with_playwright,
    is_valid_email,
    is_valid_phone,
    looks_like_spa_shell,
    normalize_url,
    scrape_website,
    validate_public_host,
)

__all__ = [
    "ContactItem",
    "PageResult",
    "ScrapeResult",
    "ScrapeValidationError",
    "extract_contacts_from_html",
    "extract_emails",
    "extract_phones",
    "fetch_html",
    "fetch_html_with_playwright",
    "is_valid_email",
    "is_valid_phone",
    "looks_like_spa_shell",
    "normalize_url",
    "scrape_website",
    "validate_public_host",
]
