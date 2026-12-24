"""Request-to-provider matching used to create RequestMatch records."""

from django.db import transaction
from django.utils import timezone

from ..models import (
    MatchAlertPreference,
    Provider,
    ProviderServiceArea,
    ProviderSpecialty,
    RequestMatch,
    ServiceRequest,
)


def _preference_allows(preference, service_request):
    if preference is None:
        return True
    if preference.min_budget is not None:
        if (
            service_request.budget_max is not None
            and service_request.budget_max < preference.min_budget
        ):
            return False
    keywords = [str(keyword).strip().lower() for keyword in preference.keywords or []]
    keywords = [keyword for keyword in keywords if keyword]
    if keywords:
        haystack = f"{service_request.title} {service_request.description}".lower()
        if not any(keyword in haystack for keyword in keywords):
            return False
    return True


def matching_providers(service_request):
    """Return providers whose profile and alert filters match the request."""

    if service_request.kind != ServiceRequest.Kind.PUBLIC_SERVICE:
        return []
    specialty_provider_ids = ProviderSpecialty.objects.filter(
        service_id=service_request.service_id
    ).values_list("provider_id", flat=True)
    area_provider_ids = ProviderServiceArea.objects.filter(
        city__iexact=service_request.city,
        state__iexact=service_request.state,
    ).values_list("provider_id", flat=True)
    providers = (
        Provider.objects.filter(pk__in=specialty_provider_ids)
        .filter(pk__in=area_provider_ids)
        .exclude(admins__user_id=service_request.client_id)
        .distinct()
    )
    preferences = {
        preference.provider_id: preference
        for preference in MatchAlertPreference.objects.filter(
            provider__in=providers
        )
    }
    return [
        provider
        for provider in providers
        if _preference_allows(preferences.get(provider.pk), service_request)
    ]


def match_service_request(service_request):
    """Create missing idempotent matches for an open service request."""

    if service_request.kind != ServiceRequest.Kind.PUBLIC_SERVICE:
        return []
    if service_request.status != ServiceRequest.Status.OPEN:
        return []
    if service_request.expires_at <= timezone.now():
        return []

    matches = []
    with transaction.atomic():
        for provider in matching_providers(service_request):
            match, created = RequestMatch.objects.get_or_create(
                service_request=service_request,
                provider=provider,
            )
            if created:
                matches.append(match)
    return matches
