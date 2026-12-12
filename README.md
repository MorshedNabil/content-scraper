# Content Scrapper

A Django + Python web application and CLI tool for extracting **names**, **email addresses**, and **phone numbers** from public websites—including static HTML, nested tables (English & Bangla), and JavaScript-rendered SPAs (React/Vite).

## Features
- **Paired Contact Extraction:** Pairs each email with its corresponding name, phone number, and source URL using BeautifulSoup and regex.
- **SPA Support:** Automatically falls back to headless Chromium via Playwright (`render_js="auto"`) when a client-side SPA shell is detected.
- **Multilingual & Local Formats:** Supports Unicode names (including Bangla), Bangla numerals (`০`–`৯`), and unformatted 11-digit mobile numbers.
- **Web UI & JSON API:** Submit URLs via the web form (`/`), or call `/api/scrape/` (`GET` or `POST`).
- **Excel Export:** Download the extracted contacts table as an `.xlsx` file (`/export/excel/`).
- **Health Check:** `/health/` returns `{"status": "ok"}` for uptime monitoring.

## Setup
```cmd
.venv\bin\activate.bat
pip install -r requirements.txt
python -m playwright install chromium
python manage.py migrate
```

## Usage

### Web App
```cmd
python manage.py runserver
```
Open `http://127.0.0.1:8000/` to scrape a website and export results to Excel.

### CLI
```cmd
python -m scrapper https://example.com --max-pages 5
```

## Tests
```cmd
python -m unittest scrapper.tests -v
python manage.py test home -v 2
```
