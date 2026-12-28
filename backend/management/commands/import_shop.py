from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.core.exceptions import ValidationError as EmailError
from django.db import transaction
from rest_framework.exceptions import ValidationError

from backend.importer import apply_price, read_price
from backend.models import Shop


class Command(BaseCommand):
    help = "Проверить или импортировать полный YAML-прайс магазина"

    def add_arguments(self, parser):
        parser.add_argument("file", type=Path)
        parser.add_argument("--owner", help="Email владельца магазина")
        parser.add_argument("--dry-run", action="store_true", help="Только проверить файл")

    def handle(self, file, owner, dry_run, **options):
        try:
            with file.open("rb") as stream:
                data = read_price(stream)
        except (OSError, ValidationError) as exc:
            raise CommandError(str(exc)) from exc

        if dry_run:
            self.stdout.write(
                f"{data['shop']}: категорий {len(data['categories'])}, "
                f"товаров {len(data['goods'])}. Без записи в базу."
            )
            return

        if not owner or len(owner) > 150:
            raise CommandError("Укажите email поставщика через --owner.")
        try:
            validate_email(owner)
        except EmailError as exc:
            raise CommandError("Некорректный email поставщика.") from exc

        email = owner.lower()
        with transaction.atomic():
            user, created = get_user_model().objects.get_or_create(
                username=email, defaults={"email": email}
            )
            if created:
                user.set_unusable_password()
                user.save(update_fields=["password"])
                Shop.objects.create(owner=user, name=data["shop"])
            if not hasattr(user, "shop"):
                raise CommandError("У этого пользователя нет магазина.")
            count = apply_price(user.shop, file.name, data)
        self.stdout.write(f"Обработано товаров: {count}")
