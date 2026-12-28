from django.urls import path

from . import accounts, catalog, purchases, views

urlpatterns = [
    path("health", views.health, name="health"),
    path("user/register", accounts.register, name="user-register"),
    path("user/register/confirm", accounts.confirm, name="user-register-confirm"),
    path("user/login", accounts.login, name="user-login"),
    path("user/details", accounts.details, name="user-details"),
    path("user/password_reset", accounts.reset_request, name="password-reset"),
    path("user/password_reset/confirm", accounts.reset_confirm, name="password-reset-confirm"),
    path("user/contact", purchases.contacts, name="user-contact"),
    path("shops", catalog.shops, name="shops"),
    path("categories", catalog.categories, name="categories"),
    path("products", catalog.products, name="products"),
    path("products/<int:pk>", catalog.products, name="product-detail"),
    path("basket", purchases.basket, name="basket"),
    path("order", purchases.orders, name="order"),
    path("order/<int:pk>", purchases.detail, name="order-detail"),
    path("order/<int:pk>/status", purchases.change_status, name="order-status"),
    path("partner/update", views.partner_update, name="partner-update"),
    path("partner/state", catalog.state, name="partner-state"),
    path("partner/orders", purchases.partner_orders, name="partner-orders"),
]
