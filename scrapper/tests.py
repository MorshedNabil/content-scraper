"""Unit tests for the BeautifulSoup + regex website contact scraper."""

import unittest

from scrapper import (
    ScrapeValidationError,
    extract_contacts_from_html,
    extract_emails,
    extract_phones,
    looks_like_spa_shell,
    normalize_url,
    scrape_website,
    validate_public_host,
)


class EmailExtractionTests(unittest.TestCase):
    def test_extracts_and_deduplicates_emails_ignoring_assets(self) -> None:
        text = """
        Contact Sales@ExampleCorp.com or support@examplecorp.com.
        Ignore asset logo@2x.png, icon@3x.webp, and main@1.0.css.
        Encoded: info&#64;examplecorp.com
        """
        emails = extract_emails(text)
        self.assertEqual(
            emails,
            ["sales@examplecorp.com", "support@examplecorp.com", "info@examplecorp.com"],
        )

    def test_extracts_mailto_data_email_and_json_ld(self) -> None:
        html = """
        <html>
          <head>
            <title>Contact Us</title>
            <script type="application/ld+json">
              {"@type": "Organization", "email": "press@acme.io", "telephone": "+1-555-867-5309"}
            </script>
            <script>
              var ignore = "script_noise@acme.io";
            </script>
          </head>
          <body>
            <a href="mailto:Hello@Acme.io?subject=Inquiry">Email</a>
            <span data-email="billing@acme.io">Billing</span>
            <p>Or write to team@acme.io.</p>
          </body>
        </html>
        """
        title, emails, phones, _ = extract_contacts_from_html(html, "https://acme.io/")
        self.assertEqual(title, "Contact Us")
        self.assertEqual(
            emails,
            ["hello@acme.io", "billing@acme.io", "team@acme.io", "press@acme.io"],
        )
        self.assertIn("+1-555-867-5309", phones)


class PhoneExtractionTests(unittest.TestCase):
    def test_extracts_valid_phones_and_filters_false_positives(self) -> None:
        text = """
        US Office: (555) 234-5678
        UK Office: +44 20 7946 0958
        Local: 01711-223-344
        Published on 2026-12-01 and 01/12/2026.
        Server IP 192.168.1.1 running v1.2.3.4, placeholder 000-000-0000, short 12-34-56.
        """
        phones = extract_phones(text)
        self.assertEqual(
            phones,
            ["(555) 234-5678", "+44 20 7946 0958", "01711-223-344"],
        )

    def test_deduplicates_tel_and_text_preferring_international_plus(self) -> None:
        phones = extract_phones(
            "Call +1 (555) 123-4567 today!",
            extra_tel_links=["15551234567"],
        )
        self.assertEqual(phones, ["+1 (555) 123-4567"])


class UrlAndSecurityTests(unittest.TestCase):
    def test_normalize_url(self) -> None:
        self.assertEqual(normalize_url("example.com"), "https://example.com/")
        self.assertEqual(
            normalize_url("http://example.com/contact#form"),
            "http://example.com/contact",
        )
        with self.assertRaises(ScrapeValidationError):
            normalize_url("ftp://example.com/file")
        with self.assertRaises(ScrapeValidationError):
            normalize_url("")

    def test_blocks_private_and_local_hosts(self) -> None:
        for host in ("localhost", "127.0.0.1", "10.0.0.1", "192.168.1.50"):
            with self.assertRaises(ScrapeValidationError):
                validate_public_host(host)


class CrawlWebsiteTests(unittest.TestCase):
    def test_crawls_contact_page_first_and_aggregates_results(self) -> None:
        pages = {
            "https://example.org/": """
                <html><head><title>Home</title></head><body>
                  <a href="/blog">Blog</a>
                  <a href="/contact">Contact</a>
                  <a href="https://external.org/about">External</a>
                  <a href="/brochure.pdf">PDF</a>
                  <p>General: info@example.org</p>
                </body></html>
            """,
            "https://example.org/contact": """
                <html><head><title>Contact</title></head><body>
                  <a href="mailto:support@example.org">Support</a>
                  <a href="tel:+1-555-321-7654">Call us</a>
                </body></html>
            """,
            "https://example.org/blog": """
                <html><head><title>Blog</title></head><body>
                  <p>Author: editor@example.org</p>
                </body></html>
            """,
        }

        visited: list[str] = []

        def mock_fetcher(url: str, timeout: int) -> tuple[str, int, str]:
            visited.append(url)
            if url not in pages:
                raise ValueError("HTTP 404: Not Found")
            return url, 200, pages[url]

        result = scrape_website(
            "https://example.org",
            max_pages=2,
            fetcher=mock_fetcher,
            check_public_host=False,
        )

        # Should crawl home and /contact (max_pages=2), skipping /blog and external links
        self.assertEqual(
            visited,
            ["https://example.org/", "https://example.org/contact"],
        )
        self.assertEqual(
            [(e.value, e.sources) for e in result.emails],
            [
                ("info@example.org", ["https://example.org/"]),
                ("support@example.org", ["https://example.org/contact"]),
            ],
        )
        self.assertEqual(
            [(p.value, p.sources) for p in result.phones],
            [("+1-555-321-7654", ["https://example.org/contact"])],
        )
        self.assertEqual(len(result.pages), 2)
        self.assertEqual(result.errors, [])


class SpaRenderingTests(unittest.TestCase):
    SPA_SHELL_HTML = """
    <!doctype html>
    <html>
      <head>
        <title>Portfolio</title>
        <script type="module" crossorigin src="/assets/index-123.js"></script>
      </head>
      <body><div id="root"></div></body>
    </html>
    """

    RENDERED_SPA_HTML = """
    <!doctype html>
    <html>
      <head><title>Portfolio</title></head>
      <body>
        <div id="root">
          <h1>Welcome</h1>
          <a href="mailto:dev@example.dev">Email</a>
          <a href="tel:+1-555-999-0000">Call</a>
        </div>
      </body>
    </html>
    """

    def test_detects_spa_shell(self) -> None:
        self.assertTrue(looks_like_spa_shell(self.SPA_SHELL_HTML))
        self.assertFalse(looks_like_spa_shell(self.RENDERED_SPA_HTML + (" word" * 60)))

    def test_auto_mode_falls_back_to_playwright_for_spa(self) -> None:
        calls: list[str] = []

        def http_fetcher(url: str, timeout: int) -> tuple[str, int, str]:
            calls.append("http")
            return url, 200, self.SPA_SHELL_HTML

        def js_fetcher(url: str, timeout: int) -> tuple[str, int, str]:
            calls.append("playwright")
            return url, 200, self.RENDERED_SPA_HTML

        result = scrape_website(
            "https://spa.example.dev",
            max_pages=1,
            fetcher=http_fetcher,
            js_fetcher=js_fetcher,
            check_public_host=False,
            render_js="auto",
        )
        self.assertEqual(calls, ["http", "playwright"])
        self.assertEqual([e.value for e in result.emails], ["dev@example.dev"])
        self.assertEqual([p.value for p in result.phones], ["+1-555-999-0000"])

    def test_render_js_modes_never_and_always(self) -> None:
        calls: list[str] = []

        def http_fetcher(url: str, timeout: int) -> tuple[str, int, str]:
            calls.append("http")
            return url, 200, self.SPA_SHELL_HTML

        def js_fetcher(url: str, timeout: int) -> tuple[str, int, str]:
            calls.append("playwright")
            return url, 200, self.RENDERED_SPA_HTML

        never_res = scrape_website(
            "https://spa.example.dev",
            max_pages=1,
            fetcher=http_fetcher,
            js_fetcher=js_fetcher,
            check_public_host=False,
            render_js="never",
        )
        self.assertEqual(calls, ["http"])
        self.assertEqual(never_res.emails, [])

        calls.clear()
        always_res = scrape_website(
            "https://spa.example.dev",
            max_pages=1,
            fetcher=http_fetcher,
            js_fetcher=js_fetcher,
            check_public_host=False,
            render_js="always",
        )
        self.assertEqual(calls, ["playwright"])
        self.assertEqual([e.value for e in always_res.emails], ["dev@example.dev"])

        with self.assertRaises(ScrapeValidationError):
            scrape_website(
                "https://spa.example.dev",
                fetcher=http_fetcher,
                check_public_host=False,
                render_js="invalid",  # type: ignore[arg-type]
            )


if __name__ == "__main__":
    unittest.main()
