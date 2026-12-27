from django.urls import reverse
from rest_framework.test import APITestCase


class HealthTest(APITestCase):
    def test_api_is_available_without_login(self):
        response = self.client.get(reverse("health"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})
