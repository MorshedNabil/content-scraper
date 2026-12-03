from unittest.mock import patch

from django.contrib.staticfiles.finders import find
from django.test import TestCase

from scrapper import ScrapeResult


class StaticFilesTests(TestCase):
    def test_stylesheet_is_discoverable_and_linked(self):
        self.assertIsNotNone(find("styles/style.css"))

        response = self.client.get("/")

        self.assertContains(response, 'href="/static/styles/style.css"')


class ScrapeFormTests(TestCase):
    @patch("home.views.scrape_website")
    def test_refresh_after_scrape_shows_fresh_form(self, scrape_website):
        scrape_website.return_value = ScrapeResult(target_url="https://example.com")

        response = self.client.post(
            "/",
            {
                "url": "https://example.com",
                "max_pages": "5",
                "render_js": "auto",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/")
        result_response = self.client.get("/")
        self.assertContains(result_response, "Pages Crawled")
        self.assertContains(result_response, "beforeunload")

        refreshed_response = self.client.get("/")
        self.assertNotContains(refreshed_response, "Pages Crawled")
        self.assertContains(refreshed_response, "const hasScrapeOutput = false;")
        self.assertEqual(refreshed_response.context["url"], "")
