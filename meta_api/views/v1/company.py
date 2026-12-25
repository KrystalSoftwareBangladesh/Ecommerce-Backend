# meta_api/views/v1/company.py
from rest_framework import permissions, status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from drf_spectacular.utils import extend_schema

from meta_api.models import CompanySettings
from meta_api.serializers import (
    CompanyLogoUploadSerializer,
    CompanySettingsSerializer,
    PublicCompanySettingsSerializer,
)
from meta_api.serializers.company import _logo_url
from meta_api.services import (
    get_company_profile,
    remove_logo,
    save_logo,
)


class ManageCompanySettingsPermission(permissions.BasePermission):
    """One permission for every company settings operation."""

    def has_permission(self, request, view):
        return bool(
            request.user
            and request.user.is_authenticated
            and request.user.has_perm('meta_api.manage_company_settings')
        )


@extend_schema(tags=['Company settings'])
class CompanySettingsView(APIView):
    """``GET/PATCH /api/v1/company-settings/``: the singleton row,
    created empty on first access."""

    permission_classes = [ManageCompanySettingsPermission]
    parser_classes = [JSONParser, FormParser, MultiPartParser]

    @extend_schema(responses=CompanySettingsSerializer)
    def get(self, request):
        serializer = CompanySettingsSerializer(
            CompanySettings.get_solo(), context={'request': request},
        )
        return Response(serializer.data)

    @extend_schema(
        request=CompanySettingsSerializer,
        responses=CompanySettingsSerializer,
    )
    def patch(self, request):
        serializer = CompanySettingsSerializer(
            CompanySettings.get_solo(), data=request.data, partial=True,
            context={'request': request},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


@extend_schema(tags=['Company settings'])
class CompanyLogoView(APIView):
    """``POST/DELETE /api/v1/company-settings/logo/``."""

    permission_classes = [ManageCompanySettingsPermission]
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(
        request={'multipart/form-data': CompanyLogoUploadSerializer},
        responses=CompanySettingsSerializer,
    )
    def post(self, request):
        upload = CompanyLogoUploadSerializer(data=request.data)
        upload.is_valid(raise_exception=True)
        config = save_logo(
            CompanySettings.get_solo(), upload.validated_data['logo'],
            request.user,
        )
        return Response(
            CompanySettingsSerializer(
                config, context={'request': request},
            ).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(request=None, responses=CompanySettingsSerializer)
    def delete(self, request):
        config = remove_logo(CompanySettings.get_solo(), request.user)
        return Response(
            CompanySettingsSerializer(
                config, context={'request': request},
            ).data,
        )


@extend_schema(
    tags=['Company settings'],
    responses=PublicCompanySettingsSerializer,
)
class PublicCompanySettingsView(APIView):
    """``GET /api/v1/company-settings/public/``: name, website and logo
    only, so storefronts can show them. Never address, contact or tax."""

    authentication_classes = []
    permission_classes = []

    def get(self, request):
        config = CompanySettings.objects.filter(
            pk=CompanySettings.SINGLETON_PK,
        ).first() or CompanySettings()
        profile = get_company_profile(config)
        return Response(PublicCompanySettingsSerializer({
            'name': profile.name,
            'website': profile.website,
            'logo_url': _logo_url(request, config),
        }).data)
