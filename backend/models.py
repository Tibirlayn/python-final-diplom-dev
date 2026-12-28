from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class Shop(models.Model):
    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    name = models.CharField(max_length=150)
    filename = models.CharField(max_length=255, blank=True)
    state = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class Category(models.Model):
    name = models.CharField(max_length=150, unique=True)
    shops = models.ManyToManyField(Shop, related_name="categories", blank=True)

    def __str__(self):
        return self.name


class Product(models.Model):
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="products")
    name = models.CharField(max_length=250)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["category", "name"], name="unique_product_in_category"),
        ]

    def __str__(self):
        return self.name


class ProductInfo(models.Model):
    """Предложение конкретного магазина. Цены указаны в целых рублях."""

    shop = models.ForeignKey(Shop, on_delete=models.PROTECT, related_name="offers")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="offers")
    external_id = models.PositiveBigIntegerField()
    model = models.CharField(max_length=200, blank=True)
    description = models.TextField(blank=True)
    quantity = models.PositiveIntegerField()
    price = models.PositiveIntegerField()
    price_rrc = models.PositiveIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["shop", "external_id"], name="unique_article_in_shop"),
            models.CheckConstraint(condition=models.Q(price__gt=0), name="positive_offer_price"),
        ]

    @property
    def is_available(self):
        return self.shop.state and self.quantity > 0

    def __str__(self):
        return f"{self.product} ({self.shop})"


class Parameter(models.Model):
    name = models.CharField(max_length=150, unique=True)

    def __str__(self):
        return self.name


class ProductParameter(models.Model):
    product_info = models.ForeignKey(
        ProductInfo, on_delete=models.CASCADE, related_name="parameters"
    )
    parameter = models.ForeignKey(Parameter, on_delete=models.PROTECT)
    value = models.CharField(max_length=255)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["product_info", "parameter"], name="unique_parameter_per_offer"
            ),
        ]

    def __str__(self):
        return f"{self.parameter}: {self.value}"


class Contact(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="contacts")
    first_name = models.CharField(max_length=150, blank=True)
    last_name = models.CharField(max_length=150, blank=True)
    middle_name = models.CharField(max_length=150, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=25)
    city = models.CharField(max_length=100)
    street = models.CharField(max_length=150)
    house = models.CharField(max_length=20)
    structure = models.CharField(max_length=20, blank=True)
    building = models.CharField(max_length=20, blank=True)
    apartment = models.CharField(max_length=20, blank=True)

    def clean(self):
        super().clean()
        if self.user_id and Contact.objects.filter(user_id=self.user_id).exclude(pk=self.pk).count() >= 5:
            raise ValidationError("Можно сохранить не более пяти адресов.")

    def __str__(self):
        return f"{self.city}, {self.street}, д. {self.house}"


class Order(models.Model):
    class State(models.TextChoices):
        BASKET = "basket", "Корзина"
        NEW = "new", "Новый"
        CONFIRMED = "confirmed", "Подтверждён"
        ASSEMBLED = "assembled", "Собран"
        SENT = "sent", "Отправлен"
        DELIVERED = "delivered", "Доставлен"
        CANCELED = "canceled", "Отменён"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="orders")
    state = models.CharField(max_length=16, choices=State, default=State.BASKET)
    dt = models.DateTimeField("Дата оформления", null=True, blank=True)
    # Копия адреса сохранится, даже если покупатель удалит контакт.
    delivery = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user"], condition=models.Q(state="basket"), name="one_basket_per_user"
            ),
        ]

    @property
    def total_sum(self):
        return sum(item.amount for item in self.items.all())

    def __str__(self):
        return f"Заказ №{self.pk} — {self.get_state_display()}"


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    product_info = models.ForeignKey(ProductInfo, on_delete=models.PROTECT)
    quantity = models.PositiveIntegerField()
    price = models.PositiveIntegerField()
    name = models.CharField(max_length=250)
    shop_name = models.CharField(max_length=150)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["order", "product_info"], name="unique_offer_in_order"),
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="positive_item_quantity"),
            models.CheckConstraint(condition=models.Q(price__gt=0), name="positive_item_price"),
        ]

    @classmethod
    def from_offer(cls, order, offer, quantity):
        """Подготовить позицию с ценой и названиями на момент выбора."""
        return cls(
            order=order, product_info=offer, quantity=quantity,
            price=offer.price, name=offer.product.name, shop_name=offer.shop.name,
        )

    @property
    def amount(self):
        return self.price * self.quantity

    def __str__(self):
        return f"{self.name} × {self.quantity}"


class EmailCode(models.Model):
    """Одноразовый код с ограниченным сроком действия. Храним только хеш."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    digest = models.CharField(max_length=64, unique=True)
    created = models.DateTimeField(auto_now=True)
    registration = models.BooleanField()
