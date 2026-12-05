import json
from typing import Optional

from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from scrapper import ScrapeResult, ScrapeValidationError, scrape_website
from scrapper.scraper import (
    DEFAULT_MAX_PAGES,
    DEFAULT_RENDER_JS,
    DEFAULT_TIMEOUT_SECONDS,
    MAX_ALLOWED_PAGES,
    RenderJSMode,
)

from .services.excel_export import build_contacts_excel, build_export_filename

VALID_RENDER_MODES = ("auto", "always", "never")


def _parse_scrape_params(
    raw_url: str,
    raw_max_pages: Optional[str | int],
    raw_render_js: Optional[str],
) -> tuple[str, int, RenderJSMode]:
    url = (raw_url or "").strip()
    if not url:
        raise ScrapeValidationError("Please provide a website URL.")

    if raw_max_pages in (None, ""):
        max_pages = DEFAULT_MAX_PAGES
    else:
        try:
            max_pages = int(raw_max_pages)
        except (TypeError, ValueError) as exc:
            raise ScrapeValidationError("max_pages must be an integer.") from exc

        if not (1 <= max_pages <= MAX_ALLOWED_PAGES):
            raise ScrapeValidationError(
                f"max_pages must be between 1 and {MAX_ALLOWED_PAGES}."
            )

    render_js = (raw_render_js or DEFAULT_RENDER_JS).strip().lower()
    if render_js not in VALID_RENDER_MODES:
        raise ScrapeValidationError(
            "render_js must be one of: auto, always, never."
        )

    return url, max_pages, render_js  # type: ignore[return-value]

# ====================== Health Check Endpoint ======================
@require_http_methods(["GET"])
def health_check(request: HttpRequest) -> JsonResponse:
    """Lightweight health check endpoint for Render / uptime monitors."""
    return JsonResponse({"status": "ok"}, status=200)

# ====================== Main Views ======================
@require_http_methods(["GET", "POST"])
def index(request: HttpRequest) -> HttpResponse:
    """Render the scraper form and display results from scrape_website."""
    context: dict[str, object] = {
        "url": "",
        "max_pages": DEFAULT_MAX_PAGES,
        "render_js": DEFAULT_RENDER_JS,
        "max_allowed_pages": MAX_ALLOWED_PAGES,
        "result": None,
        "error": "",
    }

    if request.method == "POST":
        raw_url = request.POST.get("url", "")
        raw_max_pages = request.POST.get("max_pages")
        raw_render_js = request.POST.get("render_js", DEFAULT_RENDER_JS)

        context["url"] = raw_url
        context["max_pages"] = raw_max_pages or DEFAULT_MAX_PAGES
        context["render_js"] = raw_render_js or DEFAULT_RENDER_JS

        try:
            url, max_pages, render_js = _parse_scrape_params(
                raw_url, raw_max_pages, raw_render_js
            )
            result: ScrapeResult = scrape_website(
                url,
                max_pages=max_pages,
                timeout=DEFAULT_TIMEOUT_SECONDS,
                render_js=render_js,
            )
            result_dict = result.to_dict()
            context["result"] = result_dict
            context["export_contacts_json"] = json.dumps(result_dict.get("contacts", []))
            context["url"] = result.target_url
            context["max_pages"] = max_pages
            context["render_js"] = render_js
            request.session["last_export_data"] = {
                "contacts": result_dict.get("contacts", []),
                "target_url": result.target_url,
            }
        except ScrapeValidationError as exc:
            context["error"] = str(exc)
        except Exception as exc:
            context["error"] = f"Failed to scrape website: {exc}"

        request.session["index_context"] = context
        return redirect("index")

    context.update(request.session.pop("index_context", {}))
    return render(request, "home/index.html", context)


@csrf_exempt
@require_http_methods(["GET", "POST"])
def scrape_api(request: HttpRequest) -> JsonResponse:
    """JSON API endpoint that passes a URL to scrape_website and returns the result."""
    if request.method == "GET":
        raw_url = request.GET.get("url", "")
        raw_max_pages = request.GET.get("max_pages")
        raw_render_js = request.GET.get("render_js", DEFAULT_RENDER_JS)
    else:
        content_type = (request.content_type or "").lower()
        if "application/json" in content_type:
            try:
                payload = json.loads(request.body.decode("utf-8") or "{}")
            except (UnicodeDecodeError, json.JSONDecodeError):
                return JsonResponse({"error": "Invalid JSON body."}, status=400)
            if not isinstance(payload, dict):
                return JsonResponse({"error": "JSON body must be an object."}, status=400)
            raw_url = str(payload.get("url", ""))
            raw_max_pages = payload.get("max_pages")
            raw_render_js = payload.get("render_js", DEFAULT_RENDER_JS)
        else:
            raw_url = request.POST.get("url", "")
            raw_max_pages = request.POST.get("max_pages")
            raw_render_js = request.POST.get("render_js", DEFAULT_RENDER_JS)

    try:
        url, max_pages, render_js = _parse_scrape_params(
            raw_url, raw_max_pages, raw_render_js
        )
        result = scrape_website(
            url,
            max_pages=max_pages,
            timeout=DEFAULT_TIMEOUT_SECONDS,
            render_js=render_js,
        )
    except ScrapeValidationError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except Exception as exc:
        return JsonResponse({"error": f"Failed to scrape website: {exc}"}, status=500)

    return JsonResponse(result.to_dict(), status=200)


@require_http_methods(["GET", "POST"])
def export_excel(request: HttpRequest) -> HttpResponse:
    """Export the scraped contacts table as a downloadable .xlsx Excel file."""
    contacts = None
    target_url = ""

    if request.method == "POST":
        raw_contacts = request.POST.get("contacts_json", "")
        target_url = (request.POST.get("target_url", "") or "").strip()
        if raw_contacts:
            try:
                parsed = json.loads(raw_contacts)
            except json.JSONDecodeError:
                return HttpResponse("Invalid contacts data.", status=400)
            if not isinstance(parsed, list):
                return HttpResponse("Contacts data must be a list.", status=400)
            contacts = [item for item in parsed if isinstance(item, dict)]

    if contacts is None:
        session_export = request.session.get("last_export_data") or {}
        contacts = session_export.get("contacts") or []
        target_url = target_url or session_export.get("target_url", "")

    if not contacts:
        return HttpResponse("No contact data available to export.", status=400)

    excel_bytes = build_contacts_excel(contacts, target_url=target_url)
    filename = build_export_filename(target_url)

    response = HttpResponse(
        excel_bytes,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response
