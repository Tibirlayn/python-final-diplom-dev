"""Проверка покупки через HTTP без прямого обращения к моделям."""

import json
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

import yaml
from django.conf import settings
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import LiveServerTestCase, override_settings
from django.test.client import BOUNDARY, MULTIPART_CONTENT, encode_multipart


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    STATIC_URL="/static/",
    MEDIA_URL="/media/",
    ADMIN_EMAIL="warehouse@example.org",
)
class PurchaseFlowTest(LiveServerTestCase):
    host = "127.0.0.1"

    def setUp(self):
        self.http = build_opener(ProxyHandler({}))

    def api(self, path, body=None, *, token=None, expected=200):
        headers = {}
        if token:
            headers["Authorization"] = f"Token {token}"
        if isinstance(body, bytes):
            headers["Content-Type"] = MULTIPART_CONTENT
        elif body is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(body).encode()
        request = Request(f"{self.live_server_url}/api/v1/{path}", body, headers)
        try:
            response = self.http.open(request, timeout=10)
        except HTTPError as exc:
            response = exc
        with response:
            data = response.read()
            self.assertEqual(response.status, expected, f"{path}: {data[:300]!r}")
            return json.loads(data) if data else None

    def register(self, email, role):
        credentials = {"email": email, "password": "Sample-pass-937"}
        profile = dict(credentials, type=role, first_name="Анна", last_name="Орлова")
        self.api("user/register", profile, expected=201)
        message = mail.outbox[-1]
        self.assertEqual(message.to, [email])
        self.assertIn("Подтверждение регистрации", message.subject)
        code = message.body.splitlines()[-1]
        self.api("user/register/confirm", {"email": email, "token": code})
        token = self.api("user/login", credentials)["Token"]
        self.assertEqual(self.api("user/details", token=token)["type"], role)
        return token

    def open_shop(self, email, raw, count):
        token = self.register(email, "shop")
        file = SimpleUploadedFile("price.yaml", raw, content_type="application/yaml")
        body = encode_multipart(BOUNDARY, {"file": file})
        self.assertEqual(self.api("partner/update", body, token=token)["count"], count)
        shop = self.api("partner/state", {"state": True}, token=token)
        return token, shop["id"]

    def test_purchase_from_two_shops(self):
        self.assertEqual(self.api("health"), {"status": "ok"})
        raw = (settings.BASE_DIR / "data" / "shop1.yaml").read_bytes()
        first, first_id = self.open_shop("first@example.org", raw, 14)
        price = yaml.safe_load(raw)
        phone = next(row for row in price["goods"] if row["id"] == 4216313)
        phone.update(id=17, price=64000, quantity=5)
        price.update(shop="Второй магазин", goods=[phone])
        second, second_id = self.open_shop("second@example.org", yaml.safe_dump(price).encode(), 1)

        buyer = self.register("buyer@example.org", "buyer")
        offers = self.api("products?search=xr")
        offers = [row for row in offers if row["name"] == phone["name"]]
        self.assertEqual(len(offers), 2)
        self.assertEqual({row["shop"] for row in offers}, {first_id, second_id})
        lines = [{"product_info": row["id"], "quantity": 1} for row in offers]
        cart = self.api("basket", {"items": lines}, token=buyer)
        self.assertEqual(cart["total_sum"], 129000)

        address = dict(city="Омск", street="Садовая", house="2", phone="+70000000000")
        contact = self.api("user/contact", address, token=buyer, expected=201)
        checkout = {"id": cart["id"], "contact": contact["id"]}
        mail.outbox.clear()
        order = self.api("order", checkout, token=buyer, expected=201)
        self.assertEqual(order["state"], "new")
        self.assertEqual(order["total_sum"], 129000)
        self.assertEqual(order["delivery"]["city"], "Омск")
        self.assertEqual(self.api("order", token=buyer), [order])
        self.assertEqual(self.api(f"order/{order['id']}", token=buyer), order)
        self.assertEqual(self.api("basket", token=buyer)["items"], [])

        # Повторный запрос не должен создать второй заказ или списать товар ещё раз.
        self.api("order", checkout, token=buyer, expected=404)
        for offer in offers:
            current = self.api(f"products/{offer['id']}")
            self.assertEqual(current["quantity"], offer["quantity"] - 1)
        self.assertEqual(len(mail.outbox), 2)
        messages = {message.to[0]: message for message in mail.outbox}
        self.assertIn("Заказ принят", messages["buyer@example.org"].subject)
        self.assertIn("Накладная", messages[settings.ADMIN_EMAIL].subject)
        for message in messages.values():
            self.assertIn("129000", message.body)
            self.assertIn("Садовая", message.body)
            for offer in offers:
                self.assertIn(offer["shop_name"], message.body)

        for token, shop_id, total in ((first, first_id, 65000), (second, second_id, 64000)):
            orders = self.api("partner/orders", token=token)
            self.assertEqual(len(orders), 1)
            self.assertEqual(orders[0]["total_sum"], total)
            self.assertEqual([item["shop"] for item in orders[0]["items"]], [shop_id])
