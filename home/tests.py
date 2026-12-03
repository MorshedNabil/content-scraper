from django.contrib.staticfiles.finders import find
from django.test import TestCase


class StaticFilesTests(TestCase):
    def test_stylesheet_is_discoverable_and_linked(self):
        self.assertIsNotNone(find("styles/style.css"))

        response = self.client.get("/")

        self.assertContains(response, 'href="/static/styles/style.css"')
