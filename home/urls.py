from django.urls import path
from . import views

urlpatterns = [
    path("", views.index, name="index"), # for website scraping form and results
    path("api/scrape/", views.scrape_api, name="scrape_api"), # for the API endpoint
]
