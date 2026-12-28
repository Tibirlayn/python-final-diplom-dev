from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APITestCase

from .models import (
    Category, Contact, Order, OrderItem, Parameter, Product, ProductInfo, ProductParameter, Shop,
)


class HealthTest(APITestCase):
    def test_api_is_available_without_login(self):
        response = self.client.get(reverse("health"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})


class ModelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.buyer = users.create_user(username="buyer")
        cls.category = Category.objects.create(name="Смартфоны")
        cls.product = Product.objects.create(name="Телефон", category=cls.category)
        cls.offers = []
        for number, price in enumerate((65000, 64000), start=1):
            owner = users.create_user(username=f"seller{number}")
            shop = Shop.objects.create(name=f"Магазин {number}", owner=owner)
            cls.category.shops.add(shop)
            cls.offers.append(ProductInfo.objects.create(
                shop=shop, product=cls.product, external_id=17,
                quantity=5, price=price, price_rrc=69990,
            ))
        cls.cart = Order.objects.create(user=cls.buyer)

    def test_multi_shop_order_keeps_original_prices(self):
        self.assertEqual(self.cart.total_sum, 0)
        for offer in self.offers:
            OrderItem.from_offer(self.cart, offer, quantity=2).save()
        ProductInfo.objects.update(price=50000)
        self.assertEqual(self.cart.total_sum, 258000)
        self.assertEqual(self.category.shops.count(), 2)

    def test_only_one_basket(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Order.objects.create(user=self.buyer)
        self.cart.state = Order.State.NEW
        self.cart.save()
        self.assertEqual(Order.objects.create(user=self.buyer).state, Order.State.BASKET)

    def test_offer_availability(self):
        offer = self.offers[0]
        self.assertTrue(offer.is_available)
        offer.shop.state = False
        self.assertFalse(offer.is_available)
        offer.shop.state = True
        offer.quantity = 0
        self.assertFalse(offer.is_available)

    def test_article_is_unique_within_shop(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            ProductInfo.objects.create(
                shop=self.offers[0].shop, product=self.product, external_id=17,
                quantity=10, price=50000, price_rrc=60000,
            )

    def test_parameter_is_unique_within_offer(self):
        color = Parameter.objects.create(name="Цвет")
        for offer in self.offers:
            ProductParameter.objects.create(product_info=offer, parameter=color, value="Красный")
        with self.assertRaises(IntegrityError), transaction.atomic():
            ProductParameter.objects.create(
                product_info=self.offers[0], parameter=color, value="Белый"
            )

    def test_order_item_constraints(self):
        offer = self.offers[0]
        with self.assertRaises(IntegrityError), transaction.atomic():
            OrderItem.from_offer(self.cart, offer, quantity=0).save()
        OrderItem.from_offer(self.cart, offer, quantity=1).save()
        with self.assertRaises(IntegrityError), transaction.atomic():
            OrderItem.from_offer(self.cart, offer, quantity=2).save()

    def test_contact_validation_allows_editing_fifth_address(self):
        fields = dict(user=self.buyer, phone="+70000000000", city="Омск", street="Садовая")
        for house in range(1, 6):
            address = Contact.objects.create(house=str(house), **fields)
        address.apartment = "2"
        address.full_clean()
        with self.assertRaises(ValidationError):
            Contact(house="6", **fields).full_clean()
