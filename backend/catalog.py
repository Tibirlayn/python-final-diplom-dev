from django.db.models import Prefetch
from django.shortcuts import get_object_or_404
from rest_framework import serializers as s
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, BasePermission
from rest_framework.response import Response

from .models import Category, ProductInfo, ProductParameter, Shop
from .validation import validated


class Supplier(BasePermission):
    def has_permission(self, request, view):
        return hasattr(request.user, "shop")


class State(s.Serializer):
    state = s.BooleanField()


@api_view(["GET", "POST"])
@permission_classes([Supplier])
def state(request):
    shop = request.user.shop
    if request.method == "POST":
        shop.state = validated(State, request)["state"]
        shop.save(update_fields=["state"])
    return Response(dict(id=shop.id, name=shop.name, state=shop.state))


@api_view(["GET"])
@permission_classes([AllowAny])
def shops(request):
    return Response(list(Shop.objects.filter(state=True).values("id", "name")))


@api_view(["GET"])
@permission_classes([AllowAny])
def categories(request):
    rows = Category.objects.filter(shops__state=True).values("id", "name").distinct()
    return Response(list(rows))


class OfferData(s.ModelSerializer):
    parameters = s.SerializerMethodField()

    def get_parameters(self, offer):
        return {p.parameter.name: p.value for p in offer.parameters.all()}

    name = s.CharField(source="product.name")
    shop_name = s.CharField(source="shop.name")
    category = s.IntegerField(source="product.category_id")

    class Meta:
        model = ProductInfo
        fields = ("id", "external_id", "product", "name", "category", "shop", "shop_name",
                  "description", "model", "price", "price_rrc", "quantity", "parameters")


class Filters(s.Serializer):
    shop_id = s.IntegerField(required=False, min_value=1, max_value=2**63 - 1)
    category_id = s.IntegerField(required=False, min_value=1, max_value=2**63 - 1)
    search = s.CharField(required=False, allow_blank=True, max_length=150)


@api_view(["GET"])
@permission_classes([AllowAny])
def products(request, pk=None):
    parameters = ProductParameter.objects.select_related("parameter")
    rows = (
        ProductInfo.objects.select_related("shop", "product")
        .prefetch_related(Prefetch("parameters", queryset=parameters))
        .filter(shop__state=True, quantity__gt=0)
    )
    if pk is not None:
        return Response(OfferData(get_object_or_404(rows, pk=pk)).data)
    query = Filters(data=request.query_params)
    query.is_valid(raise_exception=True)
    params = query.validated_data
    if "category_id" in params:
        rows = rows.filter(product__category_id=params["category_id"])
    if "shop_id" in params:
        rows = rows.filter(shop_id=params["shop_id"])
    rows = rows.order_by("pk")
    term = params.get("search", "").casefold()
    if term:
        # SQLite LIKE не поддерживает регистронезависимый поиск по кириллице.
        rows = [
            row for row in rows
            if term in f"{row.product.name} {row.model} {row.description}".casefold()
        ]
    return Response(OfferData(rows, many=True).data)
