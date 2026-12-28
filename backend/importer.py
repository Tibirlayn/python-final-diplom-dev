from pathlib import Path

import yaml
from django.db import transaction
from rest_framework import serializers
from yaml.tokens import AliasToken

from .models import Category, Parameter, Product, ProductInfo, ProductParameter, Shop

MAX_BYTES = 2_000_000


class CategoryRow(serializers.Serializer):
    id = serializers.IntegerField(min_value=1)
    name = serializers.CharField(max_length=150)


class ProductRow(serializers.Serializer):
    id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    category = serializers.IntegerField(min_value=1)
    name = serializers.CharField(max_length=250)
    model = serializers.CharField(max_length=200, default="", allow_blank=True)
    description = serializers.CharField(default="", allow_blank=True)
    price = serializers.IntegerField(min_value=1, max_value=2**31 - 1)
    price_rrc = serializers.IntegerField(min_value=0, max_value=2**31 - 1)
    quantity = serializers.IntegerField(min_value=0, max_value=2**31 - 1)
    parameters = serializers.DictField(default=dict)

    def validate_parameters(self, values):
        result = {}
        for key, value in values.items():
            name = key.strip()
            if not name or len(name) > 150 or name in result:
                raise serializers.ValidationError("Проверьте название характеристики.")
            if type(value) not in (str, int, float, bool) or len(str(value)) > 255:
                raise serializers.ValidationError(f"Недопустимое значение «{name}».")
            result[name] = str(value)
        return result


class PriceList(serializers.Serializer):
    shop = serializers.CharField(max_length=150)
    categories = CategoryRow(many=True)
    goods = ProductRow(many=True)

    def validate(self, data):
        for section in ("categories", "goods"):
            ids = [row["id"] for row in data[section]]
            if len(ids) != len(set(ids)):
                raise serializers.ValidationError({section: "Повторяется идентификатор."})
        categories = {row["id"] for row in data["categories"]}
        for row in data["goods"]:
            if row["category"] not in categories:
                raise serializers.ValidationError(
                    {"goods": f"У товара {row['id']} неизвестная категория."}
                )
        return data


def read_price(file):
    """Проверить YAML целиком до обращения к базе данных."""
    raw = file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise serializers.ValidationError("Размер файла превышает 2 МБ.")
    try:
        if any(isinstance(token, AliasToken) for token in yaml.scan(raw)):
            raise serializers.ValidationError("Ссылки YAML не поддерживаются.")
        data = yaml.safe_load(raw)
    except (yaml.YAMLError, ValueError, RecursionError, OverflowError) as exc:
        raise serializers.ValidationError("Некорректный YAML.") from exc

    serializer = PriceList(data=data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


@transaction.atomic
def apply_price(shop, filename, data):
    """Обновить полный прайс одного магазина, сохранив ссылки из заказов."""
    shop = Shop.objects.select_for_update().get(pk=shop.pk)
    shop.name = data["shop"]
    shop.filename = Path(filename).name
    shop.save(update_fields=["name", "filename"])

    # Идентификаторы категорий действуют только внутри файла поставщика.
    categories = {
        row["id"]: Category.objects.get_or_create(name=row["name"])[0]
        for row in data["categories"]
    }
    shop.categories.set(categories.values())
    articles = [row["id"] for row in data["goods"]]
    shop.offers.exclude(external_id__in=articles).update(quantity=0)

    parameters = {}
    for row in data["goods"]:
        product, _ = Product.objects.get_or_create(
            category=categories[row["category"]], name=row["name"]
        )
        offer, _ = ProductInfo.objects.update_or_create(
            shop=shop,
            external_id=row["id"],
            defaults={
                "product": product,
                "model": row["model"],
                "description": row["description"],
                "quantity": row["quantity"],
                "price": row["price"],
                "price_rrc": row["price_rrc"],
            },
        )
        offer.parameters.all().delete()
        values = []
        for name, value in row["parameters"].items():
            if name not in parameters:
                parameters[name], _ = Parameter.objects.get_or_create(name=name)
            values.append(ProductParameter(
                product_info=offer, parameter=parameters[name], value=value
            ))
        ProductParameter.objects.bulk_create(values)
    return len(articles)
