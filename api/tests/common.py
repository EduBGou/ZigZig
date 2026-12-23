"""Shared fixtures and helpers for the API test suite."""

import tempfile
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from ..models import Bid, Provider, ProviderAdmin, Service, ServiceRequest

User = get_user_model()

PASSWORD = "Str0ng-Passw0rd!"


class AuthTestBase(APITestCase):
    @classmethod
    def setUpClass(cls):
        cls._media_dir = tempfile.TemporaryDirectory()
        cls._media_override = override_settings(MEDIA_ROOT=cls._media_dir.name)
        cls._media_override.enable()
        try:
            super().setUpClass()
        except Exception:
            cls._media_override.disable()
            cls._media_dir.cleanup()
            raise

    @classmethod
    def tearDownClass(cls):
        try:
            super().tearDownClass()
        finally:
            cls._media_override.disable()
            cls._media_dir.cleanup()

    def create_user(
        self,
        email="client@example.com",
        username="client",
        name="Client",
        password=PASSWORD,
        **extra,
    ):
        return User.objects.create_user(
            email=email,
            username=username,
            name=name,
            password=password,
            **extra,
        )

    def tokens_for(self, user):
        refresh = RefreshToken.for_user(user)
        return {"refresh": str(refresh), "access": str(refresh.access_token)}


class ProviderTestBase(AuthTestBase):
    def create_provider(
        self,
        user,
        name="Acme Services",
        provider_type="company",
        description="Home and garden services.",
    ):
        provider = Provider.objects.create(
            name=name,
            type=provider_type,
            description=description,
        )
        ProviderAdmin.objects.create(provider=provider, user=user)
        return provider

    def authenticate(self, user):
        self.client.force_authenticate(user=user)


class ServiceRequestTestBase(ProviderTestBase):
    def setUp(self):
        self.client_user = self.create_user(
            email="client@example.com", username="clientuser", name="Client User"
        )
        self.other_client = self.create_user(
            email="otherclient@example.com", username="otherclient", name="Other"
        )
        self.provider_admin = self.create_user(
            email="provider@example.com",
            username="provideradmin",
            name="Provider Admin",
        )
        self.provider = self.create_provider(self.provider_admin)
        self.service = Service.objects.create(
            name="House cleaning",
            category=Service.Category.CLEANING_ORGANIZATION,
            description="Cleaning services.",
        )

    def authenticate(self, user):
        self.client.force_authenticate(user=user)

    def request_payload(self, **overrides):
        payload = {
            "service": self.service.id,
            "title": "Clean my apartment",
            "description": "Two bedrooms and a living room.",
            "city": "Sao Paulo",
            "state": "SP",
            "neighborhood": "Pinheiros",
            "postal_code": "05422-000",
            "address_line": "Rua dos Pinheiros, 123, apartment 45",
            "latitude": "-23.561414",
            "longitude": "-46.655881",
            "budget_min": "150.00",
            "budget_max": "300.00",
            "flexible_schedule": False,
            "expires_at": (timezone.now() + timedelta(days=7)).isoformat(),
            "time_windows": [
                {
                    "window_start": (timezone.now() + timedelta(days=1)).isoformat(),
                    "window_end": (
                        timezone.now() + timedelta(days=1, hours=2)
                    ).isoformat(),
                }
            ],
        }
        payload.update(overrides)
        return payload

    def create_request(self, user=None, **overrides):
        self.authenticate(user or self.client_user)
        response = self.client.post(
            reverse("service-requests"),
            self.request_payload(**overrides),
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        return ServiceRequest.objects.get(pk=response.data["id"])

    def bid_payload(self, **overrides):
        payload = {
            "provider_id": self.provider.id,
            "pricing_model": Bid.PricingModel.FIXED,
            "price": "220.00",
            "proposed_start": (timezone.now() + timedelta(days=2)).isoformat(),
            "proposed_end": (timezone.now() + timedelta(days=2, hours=3)).isoformat(),
            "conditions": "Materials included.",
            "warranty_terms": "90 days.",
            "message": "I can do this.",
        }
        payload.update(overrides)
        return payload

    def submit_bid(self, service_request, **overrides):
        self.authenticate(self.provider_admin)
        response = self.client.post(
            reverse("service-request-bids", args=[service_request.id]),
            self.bid_payload(**overrides),
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        return Bid.objects.get(pk=response.data["id"])
