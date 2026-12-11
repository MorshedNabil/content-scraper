"""Unit tests for the BeautifulSoup + regex website contact scraper."""

import unittest

from scrapper import (
    ScrapeValidationError,
    extract_contact_records_from_html,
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


class ContactRecordPairingTests(unittest.TestCase):
    def test_pairs_name_email_and_phone_from_directory_cards(self) -> None:
        html = """
        <html><body>
          <div class="people-grid">
            <div class="people-entry">
              <h5><a href="/people/hal">Hal Abelson</a></h5>
              <p>Professor</p>
              <ul>
                <li><a href="mailto:hal@mit.edu">hal@mit.edu</a></li>
                <li>(617) 253-5856</li>
              </ul>
            </div>
            <div class="people-entry">
              <h5><a href="/people/jas">Jas Brooks</a></h5>
              <ul>
                <li><a href="mailto:jasb@mit.edu">jasb@mit.edu</a></li>
                <li>Office: 32-100</li>
              </ul>
            </div>
          </div>
        </body></html>
        """
        records = extract_contact_records_from_html(html, "https://example.edu/faculty")
        self.assertEqual(
            [(r.name, r.email, r.phone) for r in records],
            [
                ("Hal Abelson", "hal@mit.edu", "(617) 253-5856"),
                ("Jas Brooks", "jasb@mit.edu", ""),
            ],
        )

    def test_pairs_from_table_rows_and_json_ld(self) -> None:
        html = """
        <html>
          <head>
            <script type="application/ld+json">
              {"@type": "Person", "name": "Dr. Ada Lovelace", "email": "ada@analytical.org", "telephone": "+44 20 7946 0001"}
            </script>
          </head>
          <body>
            <table>
              <tbody>
                <tr>
                  <td>Grace Hopper</td>
                  <td>grace@compiler.org</td>
                  <td>(555) 101-2020</td>
                </tr>
                <tr>
                  <td>Alan Turing</td>
                  <td><a href="mailto:alan@bletchley.uk">Email</a></td>
                  <td>(555) 303-4040</td>
                </tr>
              </tbody>
            </table>
          </body>
        </html>
        """
        records = extract_contact_records_from_html(html, "https://example.org/team")
        by_email = {r.email: (r.name, r.phone) for r in records}
        self.assertEqual(by_email["grace@compiler.org"], ("Grace Hopper", "(555) 101-2020"))
        self.assertEqual(by_email["alan@bletchley.uk"], ("Alan Turing", "(555) 303-4040"))
        self.assertEqual(by_email["ada@analytical.org"], ("Dr. Ada Lovelace", "+44 20 7946 0001"))

    def test_merges_contact_fields_across_crawled_pages(self) -> None:
        pages = {
            "https://team.example.org/": """
                <html><body>
                  <div class="card">
                    <h3>Jane Doe</h3>
                    <a href="mailto:jane@team.example.org">jane@team.example.org</a>
                  </div>
                  <a href="/contact">Contact</a>
                </body></html>
            """,
            "https://team.example.org/contact": """
                <html><body>
                  <p>Reach Jane at <a href="mailto:jane@team.example.org">jane@team.example.org</a> or <a href="tel:+1-555-777-8888">+1-555-777-8888</a>.</p>
                </body></html>
            """,
        }

        def mock_fetcher(url: str, timeout: int) -> tuple[str, int, str]:
            return url, 200, pages[url]

        result = scrape_website(
            "https://team.example.org/",
            max_pages=2,
            fetcher=mock_fetcher,
            check_public_host=False,
        )
        self.assertEqual(len(result.contacts), 1)
        rec = result.contacts[0]
        self.assertEqual(rec.name, "Jane Doe")
        self.assertEqual(rec.email, "jane@team.example.org")
        self.assertEqual(rec.phone, "+1-555-777-8888")
        self.assertEqual(
            rec.sources,
            ["https://team.example.org/", "https://team.example.org/contact"],
        )

    def test_extracts_bangla_table_names_and_unformatted_phones(self) -> None:
        html = """
        <html><body>
          <table>
            <thead>
              <tr>
                <th>Sl</th>
                <th>Photo</th>
                <th>Name</th>
                <th>Designation</th>
                <th>Details</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>1</td>
                <td><img src="/p1.jpg" /></td>
                <td>আসমা ইসলাম</td>
                <td>অধ্যাপক, বাংলা</td>
                <td><b>মুঠোফোন:</b> 01716666052<br><b>ই-মেইল:</b> kashbon1971@gmail.com</td>
              </tr>
              <tr>
                <td>2</td>
                <td><img src="/p2.jpg" /></td>
                <td>কবির আহমেদ</td>
                <td>অধ্যাপক, বাংলা</td>
                <td>মুঠোফোন : ০১৭১৪৪৪০০৮৮<br>ইমেইলঃ kabir010545@gmail.com</td>
              </tr>
            </tbody>
          </table>
        </body></html>
        """
        records = extract_contact_records_from_html(html, "https://college.edu.bd/bangla")
        self.assertEqual(
            [(r.name, r.email, r.phone) for r in records],
            [
                ("আসমা ইসলাম", "kashbon1971@gmail.com", "01716666052"),
                ("কবির আহমেদ", "kabir010545@gmail.com", "01714440088"),
            ],
        )

    def test_pairs_footer_and_includes_unmatched_phones_in_contacts(self) -> None:
        html = """
        <html><body>
          <section><p>Hotline: (555) 999-1111</p></section>
          <footer>
            <a href="mailto:hello@site.org">hello@site.org</a>
            <a href="tel:+1-555-888-2222">+1-555-888-2222</a>
          </footer>
        </body></html>
        """

        def mock_fetcher(url: str, timeout: int) -> tuple[str, int, str]:
            return url, 200, html

        result = scrape_website(
            "https://site.org/",
            max_pages=1,
            fetcher=mock_fetcher,
            check_public_host=False,
        )
        self.assertEqual(
            [(c.name, c.email, c.phone, c.sources) for c in result.contacts],
            [
                ("", "hello@site.org", "+1-555-888-2222", ["https://site.org/"]),
                ("", "", "(555) 999-1111", ["https://site.org/"]),
            ],
        )

    def test_pairs_single_contact_across_separate_columns_and_multi_email_tr(self) -> None:
        html = """
        <html><body>
          <main>
            <div class="col-left"><a href="mailto:contact@company.com">contact@company.com</a></div>
            <div class="col-right"><a href="tel:+1-555-444-3333">+1-555-444-3333</a></div>
          </main>
        </body></html>
        """

        def mock_fetcher(url: str, timeout: int) -> tuple[str, int, str]:
            return url, 200, html

        result = scrape_website(
            "https://company.com/",
            max_pages=1,
            fetcher=mock_fetcher,
            check_public_host=False,
        )
        self.assertEqual(
            [(c.name, c.email, c.phone) for c in result.contacts],
            [("", "contact@company.com", "+1-555-444-3333")],
        )

        tr_html = """
        <html><body>
          <table>
            <thead><tr><th>Name</th><th>Details</th></tr></thead>
            <tbody>
              <tr>
                <td>Dr. Karim</td>
                <td>karim@uni.edu, karim.alt@gmail.com | 01711223344</td>
              </tr>
            </tbody>
          </table>
        </body></html>
        """
        records = extract_contact_records_from_html(tr_html, "https://uni.edu/")
        self.assertEqual(
            [(r.name, r.email, r.phone) for r in records],
            [
                ("Dr. Karim", "karim@uni.edu", "01711223344"),
                ("Dr. Karim", "karim.alt@gmail.com", "01711223344"),
            ],
        )

    def test_extracts_nested_key_value_bangla_teacher_cards(self) -> None:
        html = """
        <html><body>
          <table>
            <tbody>
              <td width="50%">
                <table>
                  <tr><td>নাম</td><td>মুহাম্মদ মামুন মিয়া</td></tr>
                  <tr><td>পদবি</td><td>অধ্যক্ষ</td></tr>
                </table>
              </td>
              <td width="50%">
                <table>
                  <tr><td>যোগদানের তারিখ</td><td>০৬/০৪/২০০৮</td></tr>
                  <tr><td>মোবাইল</td><td>০১৮১৯১৬২৪৩৫</td></tr>
                  <tr><td>ইমেইল</td><td>mamun.sir5@gmail.com</td></tr>
                </table>
              </td>
            </tbody>
          </table>
        </body></html>
        """
        records = extract_contact_records_from_html(html, "http://mic.edu.bd/teachers-list.php")
        self.assertEqual(
            [(r.name, r.email, r.phone) for r in records],
            [("মুহাম্মদ মামুন মিয়া", "mamun.sir5@gmail.com", "01819162435")],
        )


if __name__ == "__main__":
    unittest.main()
