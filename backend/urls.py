from django.urls import path

from .views import health, partner_update

urlpatterns = [
    path("health", health, name="health"),
    path("partner/update", partner_update, name="partner-update"),
]
