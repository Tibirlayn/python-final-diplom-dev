from rest_framework import serializers
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from .importer import apply_price, read_price


@api_view(["GET"])
@permission_classes([AllowAny])
def health(request):
    return Response({"status": "ok"})


class PriceUpload(serializers.Serializer):
    file = serializers.FileField(max_length=255)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@parser_classes([MultiPartParser])
def partner_update(request):
    if not hasattr(request.user, "shop"):
        raise PermissionDenied("Обновлять прайс может только поставщик.")
    upload = PriceUpload(data=request.data)
    upload.is_valid(raise_exception=True)
    file = upload.validated_data["file"]
    data = read_price(file)
    count = apply_price(request.user.shop, file.name, data)
    return Response({"count": count})
