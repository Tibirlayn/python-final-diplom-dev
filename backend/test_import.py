from io import BytesIO, StringIO
from unittest.mock import patch

import yaml
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import IntegrityError
from django.urls import reverse
from rest_framework.test import APITestCase

from .importer import apply_price, read_price
from .models import Order, OrderItem, Product, ProductInfo, ProductParameter, Shop

PRICE = settings.BASE_DIR / "data" / "shop1.yaml"


class ImportTests(APITestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(username="supplier")
        self.shop = Shop.objects.create(owner=self.owner, name="Магазин")
        self.url = reverse("partner-update")
        self.client.force_authenticate(self.owner)

    def upload(self, raw):
        file = SimpleUploadedFile("price.yaml", raw)
        return self.client.post(self.url, {"file": file}, format="multipart")

    def test_dry_run(self):
        output = StringIO()
        call_command("import_shop", str(PRICE), "--dry-run", stdout=output)
        self.assertIn("14", output.getvalue())
        self.assertFalse(Product.objects.exists())
        self.assertEqual(Shop.objects.count(), 1)

    def test_command_is_repeatable(self):
        for _ in range(2):
            call_command("import_shop", str(PRICE), owner="demo@example.org", stdout=StringIO())
        shop = Shop.objects.get(owner__username="demo@example.org")
        self.assertEqual(shop.categories.count(), 4)
        self.assertEqual(shop.offers.count(), 14)
        self.assertEqual(Product.objects.count(), 14)
        offer = shop.offers.get(external_id=4216292)
        self.assertEqual(offer.parameters.get(parameter__name="Цвет").value, "золотистый")

    def test_upload_and_update(self):
        raw = PRICE.read_bytes()
        self.assertEqual(self.upload(raw).data, {"count": 14})
        offer = self.shop.offers.get(external_id=4216292)
        order = Order.objects.create(user=self.owner)
        item = OrderItem.from_offer(order, offer, quantity=1)
        item.save()

        data = yaml.safe_load(raw)
        row = data["goods"][0]
        row.update(price=75000, quantity=2, parameters={"Цвет": "чёрный"})
        data["goods"] = [row]
        self.assertEqual(self.upload(yaml.safe_dump(data).encode()).data, {"count": 1})
        offer.refresh_from_db()
        item.refresh_from_db()
        self.assertEqual((offer.price, offer.quantity), (75000, 2))
        self.assertEqual(offer.parameters.get().value, "чёрный")
        self.assertEqual(item.price, 110000)
        self.assertEqual(self.shop.offers.filter(quantity=0).count(), 13)

    def test_two_shops_share_products_only(self):
        self.upload(PRICE.read_bytes())
        other = get_user_model().objects.create_user(username="other")
        shop = Shop.objects.create(owner=other, name="Другой", state=False)
        self.client.force_authenticate(other)
        self.upload(PRICE.read_bytes())
        self.assertEqual(Product.objects.count(), 14)
        self.assertEqual(ProductInfo.objects.count(), 28)
        self.upload(b"shop: Other\ncategories: []\ngoods: []")
        self.assertEqual(self.shop.offers.filter(quantity__gt=0).count(), 14)
        self.assertFalse(shop.offers.filter(quantity__gt=0).exists())
        shop.refresh_from_db()
        self.assertFalse(shop.state)

    def test_invalid_price_does_not_change_catalog(self):
        self.upload(PRICE.read_bytes())
        data = yaml.safe_load(PRICE.read_bytes())
        first = data["goods"][0]
        for rows in ([first, first], [dict(first, category=999)], [dict(first, price=-1)]):
            data["goods"] = rows
            self.assertEqual(self.upload(yaml.safe_dump(data).encode()).status_code, 400)
        self.assertEqual(self.upload(b"shop: [").status_code, 400)
        self.assertEqual(self.shop.offers.filter(quantity__gt=0).count(), 14)

    def test_transaction_rolls_back(self):
        data = read_price(BytesIO(PRICE.read_bytes()))
        with patch.object(ProductParameter.objects, "bulk_create", side_effect=IntegrityError):
            with self.assertRaises(IntegrityError):
                apply_price(self.shop, PRICE.name, data)
        self.shop.refresh_from_db()
        self.assertEqual(self.shop.name, "Магазин")
        self.assertFalse(self.shop.categories.exists())
        self.assertFalse(Product.objects.exists())

    def test_only_shop_owner_can_upload(self):
        buyer = get_user_model().objects.create_user(username="buyer")
        self.client.force_authenticate(buyer)
        self.assertEqual(self.upload(PRICE.read_bytes()).status_code, 403)
        self.assertFalse(ProductInfo.objects.exists())
