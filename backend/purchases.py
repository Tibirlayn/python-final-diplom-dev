from functools import partial

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import F, Prefetch
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers as s
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response

from .catalog import Supplier
from .models import Contact, Order, OrderItem, ProductInfo
from .validation import validated

State = Order.State


class Address(s.ModelSerializer):
    class Meta:
        model = Contact
        exclude = ("user",)


class Identifier(s.Serializer):
    id = s.IntegerField(min_value=1, max_value=2**63 - 1)


@api_view(["GET", "POST", "DELETE"])
@transaction.atomic
def contacts(request):
    rows = Contact.objects.filter(user=request.user)
    if request.method == "GET":
        return Response(Address(rows, many=True).data)
    if request.method == "DELETE":
        get_object_or_404(rows, pk=validated(Identifier, request)["id"]).delete()
        return Response(status=204)
    if rows.count() >= 5:
        raise s.ValidationError("Можно сохранить до пяти адресов.")
    address = Address(data=request.data)
    address.is_valid(raise_exception=True)
    address.save(user=request.user)
    return Response(address.data, status=201)


class Position(s.Serializer):
    product_info = s.IntegerField(min_value=1, max_value=2**63 - 1)
    quantity = s.IntegerField(min_value=1, max_value=2**31 - 1)


class Positions(s.Serializer):
    items = Position(many=True, allow_empty=False)


class Removal(s.Serializer):
    items = s.ListField(child=s.IntegerField(min_value=1, max_value=2**63 - 1), allow_empty=False)


class Checkout(Identifier):
    contact = s.IntegerField(min_value=1, max_value=2**63 - 1)


def order_data(order):
    items = [
        dict(id=i.pk, product_info=i.product_info_id, name=i.name, shop=i.product_info.shop_id,
             shop_name=i.shop_name, price=i.price, quantity=i.quantity, amount=i.amount)
        for i in order.items.all()
    ]
    return dict(id=order.pk, dt=order.dt, state=order.state, delivery=order.delivery,
                items=items, total_sum=order.total_sum)


def save_position(cart, row, increment):
    offer = get_object_or_404(
        ProductInfo.objects.select_related("shop", "product"), pk=row["product_info"], shop__state=True
    )
    item = OrderItem.objects.filter(order=cart, product_info=offer).first()
    quantity = row["quantity"]
    if item is not None and increment:
        quantity += item.quantity
    if quantity > offer.quantity:
        raise s.ValidationError(f"Доступно только {offer.quantity} шт.")
    if item is None:
        item = OrderItem.from_offer(cart, offer, quantity)
    else:
        item.quantity = quantity
        item.price = offer.price
        item.name = offer.product.name
        item.shop_name = offer.shop.name
    item.save()


@api_view(["GET", "POST", "PUT", "DELETE"])
@transaction.atomic
def basket(request):
    cart, _ = Order.objects.get_or_create(user=request.user, state=State.BASKET)
    if request.method == "DELETE":
        ids = validated(Removal, request)["items"]
        cart.items.filter(pk__in=ids).delete()
    elif request.method in ("POST", "PUT"):
        for row in validated(Positions, request)["items"]:
            save_position(cart, row, request.method == "POST")
    cart = orders_queryset().get(pk=cart.pk)
    return Response(order_data(cart))


def notify(order):
    data = order_data(order)
    address = order.delivery
    lines = [
        f"Заказ №{order.pk} от {timezone.localtime(order.dt):%d.%m.%Y %H:%M}",
        f"Получатель: {address['last_name']} {address['first_name']} {address['middle_name']}",
        f"Телефон: {address['phone']}, email: {address['email']}",
        f"{address['city']}, {address['street']}, д. {address['house']}",
    ]
    for field, label in (("structure", "Корпус"), ("building", "Строение"), ("apartment", "Квартира")):
        if address[field]:
            lines.append(f"{label} {address[field]}")
    for item in data["items"]:
        lines.append("{shop_name} / №{product_info} {name}: {quantity} × {price} = {amount}".format(**item))
    lines.append(f"Итого: {data['total_sum']} руб.")
    for title, email in (("Заказ принят", order.user.email), ("Накладная", settings.ADMIN_EMAIL)):
        transaction.on_commit(
            partial(send_mail, f"{title} №{order.pk}", "\n".join(lines), None, [email]),
            robust=True,
        )


def orders_queryset(shop=None):
    items = OrderItem.objects.select_related("product_info").order_by("pk")
    if shop:
        items = items.filter(product_info__shop=shop)
    return Order.objects.prefetch_related(Prefetch("items", queryset=items)).order_by("-dt", "-id")


@transaction.atomic
def checkout(request):
    data = validated(Checkout, request)
    user = request.user
    cart = get_object_or_404(Order.objects.select_for_update(), pk=data["id"], user=user, state=State.BASKET)
    contact = get_object_or_404(Contact, pk=data["contact"], user=user)
    items = list(cart.items.order_by("product_info_id"))
    if not items:
        raise s.ValidationError("Корзина пуста.")
    for item in items:
        available = ProductInfo.objects.filter(
            pk=item.product_info_id, shop__state=True, quantity__gte=item.quantity,
            price=item.price, product__name=item.name, shop__name=item.shop_name,
        )
        if not available.update(quantity=F("quantity") - item.quantity):
            raise s.ValidationError(f"Условия изменились. Обновите позицию «{item.name}».")
    cart.delivery = dict(Address(contact).data)
    for field in ("first_name", "last_name", "email"):
        if not cart.delivery[field]:
            cart.delivery[field] = getattr(user, field)
    cart.dt = timezone.now()
    cart.state = State.NEW
    cart.save()
    order = orders_queryset().select_related("user").get(pk=cart.pk)
    notify(order)
    return Response(order_data(order), status=201)


@api_view(["GET", "POST"])
def orders(request):
    if request.method == "POST":
        return checkout(request)
    rows = orders_queryset().filter(user=request.user).exclude(state=State.BASKET)
    return Response([order_data(row) for row in rows])


@api_view(["GET"])
def detail(request, pk):
    rows = orders_queryset().exclude(state=State.BASKET)
    if not request.user.is_staff:
        rows = rows.filter(user=request.user)
    return Response(order_data(get_object_or_404(rows, pk=pk)))


@api_view(["GET"])
@permission_classes([Supplier])
def partner_orders(request):
    shop = request.user.shop
    rows = orders_queryset(shop).filter(items__product_info__shop=shop).exclude(state=State.BASKET)
    return Response([order_data(row) for row in rows.distinct()])


TRANSITIONS = {
    State.NEW: (State.CONFIRMED, State.CANCELED),
    State.CONFIRMED: (State.ASSEMBLED, State.CANCELED),
    State.ASSEMBLED: (State.SENT, State.CANCELED),
    State.SENT: (State.DELIVERED,),
}


class Status(s.Serializer):
    state = s.ChoiceField(choices=State.choices)


@api_view(["PATCH"])
@permission_classes([IsAdminUser])
@transaction.atomic
def change_status(request, pk):
    order = get_object_or_404(Order.objects.select_for_update(), pk=pk)
    state = validated(Status, request)["state"]
    if state not in TRANSITIONS.get(order.state, ()):
        raise s.ValidationError("Недопустимый переход статуса.")
    if state == State.CANCELED:
        for item in order.items.order_by("product_info_id"):
            ProductInfo.objects.filter(pk=item.product_info_id).update(quantity=F("quantity") + item.quantity)
    order.state = state
    order.save(update_fields=["state"])
    return Response(order_data(orders_queryset().get(pk=order.pk)))
