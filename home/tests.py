import io
import json
from unittest.mock import patch

from django.test import TestCase
from openpyxl import load_workbook

from scrapper import ContactItem, ContactRecord, PageResult, ScrapeResult

from .services.excel_export import build_contacts_excel, build_export_filename


class ExcelExportServiceTests(TestCase):
    def test_build_export_filename(self) -> None:
        self.assertEqual(
            build_export_filename("https://www.eecs.mit.edu/role/faculty-cs/"),
            "contacts_www.eecs.mit.edu.xlsx",
        )
        self.assertEqual(build_export_filename(""), "contacts.xlsx")

    def test_build_contacts_excel_writes_headers_and_rows(self) -> None:
        contacts = [
            {
                "name": "Hal Abelson",
                "email": "hal@mit.edu",
                "phone": "(617) 253-5856",
                "sources": ["https://www.eecs.mit.edu/role/faculty-cs/"],
            },
            {
                "name": "=SUM(A1:A2)",
                "email": "info@example.com",
                "phone": "",
                "sources": [],
            },
        ]
        xlsx_bytes = build_contacts_excel(contacts, target_url="https://example.com")
        workbook = load_workbook(io.BytesIO(xlsx_bytes))
        self.assertIn("Contacts", workbook.sheetnames)
        sheet = workbook["Contacts"]

        rows = list(sheet.iter_rows(values_only=True))
        self.assertEqual(rows[0], ("Name", "Email", "Phone", "Source"))
        self.assertEqual(
            rows[1],
            (
                "Hal Abelson",
                "hal@mit.edu",
                "(617) 253-5856",
                "https://www.eecs.mit.edu/role/faculty-cs/",
            ),
        )
        self.assertEqual(
            rows[2],
            ("'=SUM(A1:A2)", "info@example.com", "N/A", "N/A"),
        )


class ExportExcelViewTests(TestCase):
    def test_export_excel_post_returns_valid_xlsx(self) -> None:
        contacts = [
            {
                "name": "Jane Doe",
                "email": "jane@example.com",
                "phone": "+1-555-123-4567",
                "sources": ["https://example.com/contact"],
            }
        ]
        response = self.client.post(
            "/export/excel/",
            data={
                "target_url": "https://example.com",
                "contacts_json": json.dumps(contacts),
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Content-Type"],
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        self.assertIn(
            'attachment; filename="contacts_example.com.xlsx"',
            response["Content-Disposition"],
        )

        workbook = load_workbook(io.BytesIO(response.content))
        rows = list(workbook["Contacts"].iter_rows(values_only=True))
        self.assertEqual(
            rows[1],
            ("Jane Doe", "jane@example.com", "+1-555-123-4567", "https://example.com/contact"),
        )

    def test_export_excel_requires_contacts(self) -> None:
        response = self.client.post("/export/excel/")
        self.assertEqual(response.status_code, 400)

    @patch("home.views.scrape_website")
    def test_scrape_renders_export_button_and_session_fallback(self, mock_scrape) -> None:
        mock_scrape.return_value = ScrapeResult(
            target_url="https://example.com/",
            emails=[ContactItem(value="hello@example.com", sources=["https://example.com/"])],
            phones=[ContactItem(value="(555) 222-3333", sources=["https://example.com/"])],
            contacts=[
                ContactRecord(
                    name="Alice Example",
                    email="hello@example.com",
                    phone="(555) 222-3333",
                    sources=["https://example.com/"],
                )
            ],
            pages=[PageResult(url="https://example.com/", status_code=200, title="Home")],
            duration_ms=42,
        )

        post_resp = self.client.post(
            "/",
            data={"url": "https://example.com", "max_pages": "1", "render_js": "auto"},
            follow=True,
        )
        self.assertEqual(post_resp.status_code, 200)
        self.assertContains(post_resp, "Export to Excel")
        self.assertContains(post_resp, "Alice Example")
        self.assertNotContains(post_resp, "All Extracted Phone Numbers")

        export_resp = self.client.get("/export/excel/")
        self.assertEqual(export_resp.status_code, 200)
        workbook = load_workbook(io.BytesIO(export_resp.content))
        rows = list(workbook["Contacts"].iter_rows(values_only=True))
        self.assertEqual(
            rows[1],
            ("Alice Example", "hello@example.com", "(555) 222-3333", "https://example.com/"),
        )

    def test_health_check_returns_ok(self) -> None:
        response = self.client.get("/health/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})
