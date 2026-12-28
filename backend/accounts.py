from datetime import timedelta
from hashlib import sha256
from secrets import token_urlsafe

from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password as check_password
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import serializers as s
from rest_framework.authtoken.models import Token
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import APIException
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from .models import EmailCode, Shop
from .validation import validated


def validate_password(password, user):
    try:
        check_password(password, user)
    except ValidationError as exc:
        raise s.ValidationError({"password": exc.messages}) from exc


class Email(s.Serializer):
    email = s.EmailField(max_length=150)

    def validate_email(self, value):
        return value.lower()


class Login(Email):
    password = s.CharField(trim_whitespace=False, max_length=256)


class Registration(Login):
    first_name = s.CharField(max_length=150)
    last_name = s.CharField(max_length=150)
    type = s.ChoiceField(choices=["shop", "buyer"], default="buyer")


class Confirmation(Email):
    token = s.CharField(max_length=100)


class Reset(s.Serializer):
    token = s.CharField(max_length=100)
    password = s.CharField(trim_whitespace=False, max_length=256)


class MailUnavailable(APIException):
    status_code = 503
    default_detail = "Не удалось отправить код. Повторите запрос позже."
    default_code = "mail_unavailable"


@transaction.atomic
def issue_code(user, subject):
    code = token_urlsafe(32)
    EmailCode.objects.update_or_create(
        user=user, defaults={"digest": sha256(code.encode()).hexdigest(), "registration": not user.is_active}
    )
    try:
        sent = send_mail(subject, f"Код действует 30 минут.\n{code}", None, [user.email])
    except OSError as exc:
        raise MailUnavailable() from exc
    if not sent:
        raise MailUnavailable()


def consume_code(token, **filters):
    code = EmailCode.objects.select_for_update().filter(
        digest=sha256(token.encode()).hexdigest(),
        created__gte=timezone.now() - timedelta(minutes=30), **filters
    ).first()
    if not code:
        raise s.ValidationError("Код недействителен или устарел.")
    code.delete()
    return code.user


@api_view(["POST"])
@permission_classes([AllowAny])
@transaction.atomic
def register(request):
    data = validated(Registration, request)
    role = data.pop("type")
    password = data.pop("password")
    user = User(username=data["email"], is_active=False, **data)
    validate_password(password, user)
    user.set_password(password)
    try:
        user.save()
    except IntegrityError as exc:
        raise s.ValidationError("Email уже зарегистрирован.") from exc
    if role == "shop":
        Shop.objects.create(owner=user, name=data["email"], state=False)
    issue_code(user, "Подтверждение регистрации")
    return Response({"Status": True}, status=201)


@api_view(["POST"])
@permission_classes([AllowAny])
@transaction.atomic
def confirm(request):
    data = validated(Confirmation, request)
    user = consume_code(
        data["token"], user__username=data["email"], user__is_active=False, registration=True
    )
    user.is_active = True
    user.save()
    return Response({"Status": True})


@api_view(["POST"])
@permission_classes([AllowAny])
def login(request):
    data = validated(Login, request)
    user = authenticate(username=data["email"], password=data["password"])
    if not user:
        raise s.ValidationError("Проверьте пароль и подтверждение email.")
    token, _ = Token.objects.get_or_create(user=user)
    return Response({"Token": token.key})


@api_view(["POST"])
@permission_classes([AllowAny])
def reset_request(request):
    user = User.objects.filter(username=validated(Email, request)["email"]).first()
    if user and (user.is_active or EmailCode.objects.filter(user=user, registration=True).exists()):
        issue_code(user, "Сброс пароля" if user.is_active else "Подтверждение регистрации")
    return Response({"Status": True})


@api_view(["POST"])
@permission_classes([AllowAny])
@transaction.atomic
def reset_confirm(request):
    data = validated(Reset, request)
    user = consume_code(data["token"], user__is_active=True, registration=False)
    validate_password(data["password"], user)
    user.set_password(data["password"])
    user.save()
    Token.objects.filter(user=user).delete()
    return Response({"Status": True})


@api_view(["GET"])
def details(request):
    user = request.user
    return Response(dict(email=user.email, first_name=user.first_name, last_name=user.last_name,
                         type="shop" if hasattr(user, "shop") else "buyer"))
