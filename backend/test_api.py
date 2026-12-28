from datetime import timedelta
from unittest.mock import patch

import yaml
from django.conf import settings
from django.contrib.auth.models import User
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from .models import EmailCode, Product, ProductInfo, Shop

API = "/api/v1/"


class AccountsTest(APITestCase):
    def test_registration_can_be_retried_after_mail_failure(self):
        data = dict(email="shop@example.org", first_name="Иван", last_name="Петров",
                    password="Seller-pass-692", type="shop")
        with patch("backend.accounts.send_mail", side_effect=TimeoutError):
            response = self.client.post(API + "user/register", data, format="json")
        self.assertEqual(response.status_code, 503)
        self.assertFalse(User.objects.exists())
        self.assertFalse(Shop.objects.exists())
        self.assertFalse(EmailCode.objects.exists())
        response = self.client.post(API + "user/register", data, format="json")
        self.assertEqual(response.status_code, 201)

    def test_failed_resend_preserves_previous_code(self):
        email = "reset@example.org"
        User.objects.create_user(username=email, email=email)
        path = API + "user/password_reset"
        self.client.post(path, {"email": email}, format="json")
        token = mail.outbox[-1].body.splitlines()[-1]
        with patch("backend.accounts.send_mail", return_value=0):
            response = self.client.post(path, {"email": email}, format="json")
        self.assertEqual(response.status_code, 503)
        data = {"token": token, "password": "Replacement-821"}
        self.assertEqual(self.client.post(path + "/confirm", data, format="json").status_code, 200)

    def test_expired_registration_code(self):
        data = dict(email="late@example.org", first_name="Иван", last_name="Петров",
                    password="Buyer-pass-692")
        path = API + "user/register"
        self.client.post(path, data, format="json")
        EmailCode.objects.update(created=timezone.now() - timedelta(minutes=31))
        payload = {"email": data["email"], "token": mail.outbox[-1].body.splitlines()[-1]}
        self.assertEqual(self.client.post(path + "/confirm", payload, format="json").status_code, 400)
        self.assertFalse(User.objects.get().is_active)

    def test_account(self):
        def post(path, **data):
            return self.client.post(API + "user/" + path, data, format="json")

        credentials = dict(email="Maria@example.org", password="Good-Pass-420")
        profile = dict(first_name="Мария", last_name="Синицына", type="shop")
        self.assertEqual(post("register", **profile, **credentials).status_code, 201)
        self.assertEqual(post("login", **credentials).status_code, 400)
        email = credentials["email"]
        code = mail.outbox[0].body.splitlines()[-1]
        self.assertEqual(post("register/confirm", email=email, token=code).status_code, 200)
        self.assertEqual(post("register/confirm", email=email, token=code).status_code, 400)
        token = post("login", **credentials).data["Token"]
        self.client.credentials(HTTP_AUTHORIZATION="Token " + token)
        self.assertEqual(self.client.get(API + "user/details").data["type"], "shop")
        post("password_reset", email=email)
        code = mail.outbox[-1].body.splitlines()[-1]
        self.assertEqual(post("password_reset/confirm", token=code, password="123").status_code, 400)
        new = "Better-password-927"
        self.assertEqual(post("password_reset/confirm", token=code, password=new).status_code, 200)
        self.assertEqual(self.client.get(API + "user/details").status_code, 401)
        self.client.credentials()
        self.assertEqual(post("login", email=email, password=new).status_code, 200)


class PurchaseTest(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.buyer = User.objects.create_user("test@example.org", email="test@example.org")
        cls.other = User.objects.create_user("other")
        cls.suppliers = [User.objects.create_user(f"shop{i}") for i in (1, 2)]
        for owner in cls.suppliers:
            Shop.objects.create(owner=owner, name=owner.username)

    def upload(self, index):
        self.client.force_authenticate(self.suppliers[index-1])
        raw = (settings.BASE_DIR / "data" / "shop1.yaml").read_bytes()
        if index == 2:
            data = yaml.safe_load(raw)
            row = next(item for item in data["goods"] if item["id"] == 4216313)
            row.update(id=17, price=64000, quantity=5)
            data.update(shop="Второй магазин", goods=[row])
            raw = yaml.safe_dump(data).encode()
        file = SimpleUploadedFile("price.yaml", raw)
        response = self.client.post(API + "partner/update", {"file": file})
        self.assertEqual(response.status_code, 200, response.data)
        self.client.force_authenticate(self.buyer)

    def setUp(self):
        self.upload(1)
        self.upload(2)
        self.first = ProductInfo.objects.get(external_id=4216313)
        self.second = ProductInfo.objects.get(external_id=17)
        self.lines = [{"product_info": row.id, "quantity": 2} for row in (self.first, self.second)]
        self.contact = self.post("user/contact", city="Омск", street="Садовая",
                                 house="1", phone="+79999999999").data["id"]

    def post(self, url, **data):
        return self.client.post(API + url, data, format="json")

    def cart(self):
        return self.post("basket", items=self.lines).data["id"]

    def test_catalog(self):
        self.upload(1)
        self.assertEqual(Product.objects.count(), 14)
        self.assertEqual(ProductInfo.objects.count(), 15)
        self.client = APIClient()
        rows = self.client.get(API + "products", {"search": "КРАСНЫЙ", "category_id": self.first.product.category_id}).data
        self.assertEqual(len(rows), 2)
        row = self.client.get(API + f"products/{self.second.id}").data
        self.assertEqual(row["parameters"]["Цвет"], "красный")
        self.assertEqual(self.client.get(API + "basket").status_code, 401)

    def test_checkout(self):
        pk = self.cart()
        with self.captureOnCommitCallbacks(execute=True):
            result = self.post("order", id=pk, contact=self.contact)
        self.assertEqual(result.status_code, 201, result.data)
        self.assertEqual(result.data["total_sum"], 258000)
        self.assertEqual([msg.to for msg in mail.outbox], [[self.buyer.email], [settings.ADMIN_EMAIL]])
        self.assertIn("Накладная", mail.outbox[1].subject)
        for msg in mail.outbox:
            self.assertIn("258000", msg.body)
            self.assertIn("Омск", msg.body)
        self.assertEqual(self.post("order", id=pk, contact=self.contact).status_code, 404)
        self.assertEqual(self.client.get(API + "basket").data["items"], [])
        self.client.delete(API + "user/contact", {"id": self.contact}, format="json")
        self.assertEqual(self.client.get(API + "order").data[0]["state"], "new")
        self.assertEqual(self.client.get(API + f"order/{pk}").data["delivery"]["city"], "Омск")
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get(API + f"order/{pk}").status_code, 404)
        for owner in self.suppliers:
            self.client.force_authenticate(owner)
            order = self.client.get(API + "partner/orders").data[0]
            self.assertEqual([i["shop"] for i in order["items"]], [owner.shop.id])
            self.assertEqual(order["items"][0]["amount"], order["total_sum"])

    def test_stock_rollback(self):
        pk = self.cart()
        ProductInfo.objects.filter(pk=self.second.pk).update(quantity=1)
        self.assertEqual(self.post("order", id=pk, contact=self.contact).status_code, 400)
        self.first.refresh_from_db()
        self.assertEqual(self.first.quantity, 9)
        self.assertEqual(len(self.client.get(API + "basket").data["items"]), 2)

    def test_closed_shop(self):
        pk = self.cart()
        self.client.force_authenticate(self.suppliers[1])
        self.assertFalse(self.post("partner/state", state=False).data["state"])
        self.client.force_authenticate(self.buyer)
        self.assertEqual(self.client.get(API + f"products/{self.second.pk}").status_code, 404)
        self.assertEqual(self.post("order", id=pk, contact=self.contact).status_code, 400)

    def test_permissions(self):
        self.assertEqual(self.post("partner/update").status_code, 403)
        self.client.force_authenticate(self.other)
        self.assertEqual(self.post("order", id=self.cart(), contact=self.contact).status_code, 404)

    def test_invalid_upload(self):
        self.client.force_authenticate(self.suppliers[0])
        for raw in (b"[", b"shop: bad", b"shop: X\ncategories: []\ngoods: [{id: 5}]"):
            bad = SimpleUploadedFile("bad.yaml", raw)
            self.assertEqual(self.client.post(API + "partner/update", {"file": bad}).status_code, 400)
        self.assertEqual(ProductInfo.objects.filter(quantity__gt=0).count(), 15)

    def test_basket(self):
        self.cart()
        changed = self.client.put(API + "basket", {"items": [self.lines[0]]}, format="json")
        item = changed.data["items"][0]
        self.assertEqual(item["quantity"], 2)
        result = self.client.delete(API + "basket", {"items": [item["id"]]}, format="json")
        self.assertEqual(len(result.data["items"]), 1)

    def test_status(self):
        pk = self.cart()
        self.post("order", id=pk, contact=self.contact)
        path = API + f"order/{pk}/status"
        data = {"state": "canceled"}
        self.assertEqual(self.client.patch(path, data).status_code, 403)
        self.other.is_staff = True
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.patch(path, data).status_code, 200)
        self.assertEqual(self.client.patch(path, data).status_code, 400)
        self.second.refresh_from_db()
        self.assertEqual(self.second.quantity, 5)

    def test_price_change_and_history(self):
        pk = self.cart()
        ProductInfo.objects.filter(pk=self.first.pk).update(price=123)
        self.assertEqual(self.post("order", id=pk, contact=self.contact).status_code, 400)
        self.client.put(API + "basket", {"items": self.lines}, format="json")
        self.assertEqual(self.post("order", id=pk, contact=self.contact).status_code, 201)
        self.upload(1)
        history = self.client.get(API + f"order/{pk}").data
        self.assertEqual(history["total_sum"], 128246)

    def test_address_limit(self):
        for _ in range(4):
            response = self.post("user/contact", city="Омск", street="Садовая",
                                 house="2", phone="1234567")
            self.assertEqual(response.status_code, 201)
        self.assertEqual(self.post("user/contact", city="Омск", street="Садовая",
                                   house="3", phone="1234567").status_code, 400)

    def test_batch_is_atomic(self):
        self.lines[1]["quantity"] = 20
        self.assertEqual(self.post("basket", items=self.lines).status_code, 400)
        self.assertEqual(self.client.get(API + "basket").data["items"], [])

    def test_empty_basket(self):
        cart = self.client.get(API + "basket").data
        with self.captureOnCommitCallbacks(execute=True):
            result = self.post("order", id=cart["id"], contact=self.contact)
        self.assertEqual(result.status_code, 400)
        self.assertEqual(mail.outbox, [])

    def test_partner_access(self):
        self.assertEqual(self.client.get(API + "partner/orders").status_code, 403)
        self.assertEqual(self.post("partner/state", state=False).status_code, 403)
        self.assertEqual(self.client.get(API + "shops").status_code, 200)
        self.assertEqual(len(self.client.get(API + "categories").data), 4)
        self.client.force_authenticate(self.suppliers[0])
        self.assertTrue(self.client.get(API + "partner/state").data["state"])

    def test_status_sequence(self):
        pk = self.cart()
        self.post("order", id=pk, contact=self.contact)
        path = API + f"order/{pk}/status"
        self.other.is_staff = True
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.patch(path, {"state": "sent"}).status_code, 400)
        for state in ("confirmed", "assembled", "sent", "delivered"):
            self.assertEqual(self.client.patch(path, {"state": state}).data["state"], state)
        self.assertEqual(self.client.patch(path, {"state": "canceled"}).status_code, 400)
