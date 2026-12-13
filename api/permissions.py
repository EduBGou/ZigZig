from rest_framework.permissions import BasePermission

from .models import ProviderAdmin


class IsProviderAdmin(BasePermission):
    """Allow access only to users registered as admins of the provider."""

    message = "only provider admins can perform this action."

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated)

    def has_object_permission(self, request, view, obj):
        return ProviderAdmin.objects.filter(
            provider=obj,
            user=request.user,
        ).exists()
