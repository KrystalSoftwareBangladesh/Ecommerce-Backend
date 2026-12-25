# meta_api/serializers/company.py
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from meta_api.models import CompanySettings
from meta_api.services import get_company_profile


def _logo_url(request, config):
    if config.logo:
        url = config.logo.url
        return request.build_absolute_uri(url) if request else url
    return None


class CompanySettingsSerializer(serializers.ModelSerializer):
    """Stored values (what the admin form edits) plus the resolved
    ``effective`` values that documents actually print."""

    logo_url = serializers.SerializerMethodField()
    effective = serializers.SerializerMethodField()

    class Meta:
        model = CompanySettings
        fields = [
            'name', 'address', 'phone', 'email', 'website',
            'tax_id_label', 'tax_id', 'invoice_footer_note',
            'logo_url', 'effective', 'updated_at',
        ]
        read_only_fields = ['updated_at']

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_logo_url(self, obj):
        return _logo_url(self.context.get('request'), obj)

    @extend_schema_field(serializers.DictField())
    def get_effective(self, obj):
        profile = get_company_profile(obj)
        return {
            'name': profile.name,
            'address': profile.address,
            'phone': profile.phone,
            'email': profile.email,
            'website': profile.website,
            'tax_id_label': profile.tax_id_label,
            'tax_id': profile.tax_id,
            'invoice_footer_note': profile.invoice_footer_note,
            'has_logo': bool(profile.logo_path),
        }

    def update(self, instance, validated_data):
        validated_data['updated_by'] = self.context['request'].user
        return super().update(instance, validated_data)


class CompanyLogoUploadSerializer(serializers.Serializer):
    logo = serializers.FileField()


class PublicCompanySettingsSerializer(serializers.Serializer):
    name = serializers.CharField()
    website = serializers.CharField()
    logo_url = serializers.CharField(allow_null=True)
