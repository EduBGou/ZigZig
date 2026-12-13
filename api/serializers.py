from django.contrib.auth import get_user_model
from rest_framework import serializers

from .models import Provider, ProviderAdmin

User = get_user_model()


class ProviderAdminUserSerializer(serializers.ModelSerializer):
    """Public representation of a provider admin (no email)."""

    class Meta:
        model = User
        fields = ["id", "username", "name"]


class ProviderAdminSerializer(serializers.ModelSerializer):
    user = ProviderAdminUserSerializer(read_only=True)

    class Meta:
        model = ProviderAdmin
        fields = ["id", "user"]


class ProviderSerializer(serializers.ModelSerializer):
    admins = ProviderAdminSerializer(many=True, read_only=True)

    class Meta:
        model = Provider
        fields = ["id", "name", "type", "description", "created_at", "admins"]
        read_only_fields = ["id", "created_at", "admins"]
        extra_kwargs = {
            "description": {"required": True, "allow_blank": False},
        }


class ProviderAdminCreateSerializer(serializers.Serializer):
    """Resolve a user by id, email or username to add as a provider admin."""

    user_id = serializers.IntegerField(required=False)
    email = serializers.EmailField(required=False)
    username = serializers.CharField(required=False)

    def validate(self, attrs):
        lookup = None
        if attrs.get("user_id") is not None:
            lookup = {"id": attrs["user_id"]}
        elif attrs.get("email"):
            lookup = {"email": attrs["email"].strip().lower()}
        elif attrs.get("username"):
            lookup = {"username__iexact": attrs["username"].strip()}

        if lookup is None:
            raise serializers.ValidationError(
                "provide user_id, email or username."
            )

        try:
            attrs["user"] = User.objects.get(**lookup)
        except User.DoesNotExist:
            raise serializers.ValidationError({"user": "user not found."})

        return attrs
