from django.urls import path
from . import views

urlpatterns = [
    path("", views.index, name="index"), # for website scraping form and results
    path("api/scrape/", views.scrape_api, name="scrape_api"), # for the API endpoint
    path("export/excel/", views.export_excel, name="export_excel"),
    path("health/", views.health_check, name="health_check"),
]
