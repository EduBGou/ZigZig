"""Provider profile, administrator, specialty and service-area tests."""

from django.urls import reverse
from rest_framework import status

from ..models import (
    Provider,
    ProviderAdmin,
    ProviderServiceArea,
    ProviderSpecialty,
    Service,
)
from .common import ProviderTestBase


class ProviderRegistrationTests(ProviderTestBase):
    def test_create_provider_requires_authentication(self):
        response = self.client.post(
            reverse("providers"),
            {
                "name": "Acme Services",
                "type": "company",
                "description": "Home and garden services.",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(Provider.objects.count(), 0)

    def test_authenticated_user_registers_provider_and_becomes_admin(self):
        user = self.create_user(email="owner@example.com", username="owner")
        self.authenticate(user)

        response = self.client.post(
            reverse("providers"),
            {
                "name": "Acme Services",
                "type": "company",
                "description": "Home and garden services.",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        provider = Provider.objects.get()
        self.assertEqual(provider.name, "Acme Services")
        self.assertEqual(provider.type, Provider.Type.COMPANY)
        self.assertEqual(provider.description, "Home and garden services.")
        self.assertTrue(
            ProviderAdmin.objects.filter(provider=provider, user=user).exists()
        )
        self.assertEqual(response.data["admins"][0]["user"]["username"], "owner")

    def test_register_individual_provider(self):
        user = self.create_user(email="solo@example.com", username="solo")
        self.authenticate(user)

        response = self.client.post(
            reverse("providers"),
            {
                "name": "Solo Gardener",
                "type": "individual",
                "description": "Independent gardener.",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Provider.objects.get().type, Provider.Type.INDIVIDUAL)

    def test_create_provider_requires_name_description_and_valid_type(self):
        user = self.create_user()
        self.authenticate(user)

        response = self.client.post(
            reverse("providers"),
            {"type": "company", "description": "No name."},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("name", response.data)

        response = self.client.post(
            reverse("providers"),
            {"name": "No Description", "type": "company"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("description", response.data)

        response = self.client.post(
            reverse("providers"),
            {"name": "Bad Type", "type": "freelance", "description": "Invalid."},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("type", response.data)
        self.assertEqual(Provider.objects.count(), 0)

    def test_provider_list_is_public(self):
        self.create_provider(self.create_user())
        self.client.force_authenticate(user=None)

        response = self.client.get(reverse("providers"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["name"], "Acme Services")

    def test_provider_detail_is_public(self):
        provider = self.create_provider(self.create_user())
        self.client.force_authenticate(user=None)

        response = self.client.get(reverse("provider-detail", args=[provider.id]))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["id"], provider.id)
        self.assertEqual(response.data["admins"][0]["user"]["username"], "client")


class ProviderUpdateDeleteTests(ProviderTestBase):
    def setUp(self):
        self.admin = self.create_user(email="admin@example.com", username="admin")
        self.provider = self.create_provider(self.admin)

    def test_provider_admin_updates_profile(self):
        self.authenticate(self.admin)

        response = self.client.patch(
            reverse("provider-detail", args=[self.provider.id]),
            {"name": "Renamed Co", "description": "Updated description."},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.provider.refresh_from_db()
        self.assertEqual(self.provider.name, "Renamed Co")
        self.assertEqual(self.provider.description, "Updated description.")

    def test_non_admin_cannot_update_profile(self):
        other = self.create_user(email="other@example.com", username="other")
        self.authenticate(other)

        response = self.client.patch(
            reverse("provider-detail", args=[self.provider.id]),
            {"name": "Hijacked"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.provider.refresh_from_db()
        self.assertEqual(self.provider.name, "Acme Services")

    def test_update_requires_authentication(self):
        self.client.force_authenticate(user=None)

        response = self.client.patch(
            reverse("provider-detail", args=[self.provider.id]),
            {"name": "Anonymous"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_unknown_provider_returns_404(self):
        self.authenticate(self.admin)

        response = self.client.patch(
            reverse("provider-detail", args=[9999]),
            {"name": "Missing"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_provider_admin_deletes_profile(self):
        self.authenticate(self.admin)

        response = self.client.delete(
            reverse("provider-detail", args=[self.provider.id])
        )

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Provider.objects.filter(pk=self.provider.id).exists())

    def test_non_admin_cannot_delete_profile(self):
        other = self.create_user(email="other@example.com", username="other")
        self.authenticate(other)

        response = self.client.delete(
            reverse("provider-detail", args=[self.provider.id])
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertTrue(Provider.objects.filter(pk=self.provider.id).exists())


class ProviderAdminManagementTests(ProviderTestBase):
    def setUp(self):
        self.admin = self.create_user(email="admin@example.com", username="admin")
        self.provider = self.create_provider(self.admin)
        self.other = self.create_user(email="other@example.com", username="other")

    def test_admins_are_publicly_listed_by_username(self):
        self.client.force_authenticate(user=None)

        response = self.client.get(reverse("provider-admins", args=[self.provider.id]))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["user"]["username"], "admin")

    def test_provider_admin_adds_admin_by_user_id(self):
        self.authenticate(self.admin)

        response = self.client.post(
            reverse("provider-admins", args=[self.provider.id]),
            {"user_id": self.other.id},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(
            ProviderAdmin.objects.filter(
                provider=self.provider, user=self.other
            ).exists()
        )

    def test_provider_admin_adds_admin_by_email(self):
        self.authenticate(self.admin)

        response = self.client.post(
            reverse("provider-admins", args=[self.provider.id]),
            {"email": "OTHER@example.com"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["user"]["username"], "other")

    def test_non_admin_cannot_add_admin(self):
        self.authenticate(self.other)

        response = self.client.post(
            reverse("provider-admins", args=[self.provider.id]),
            {"user_id": self.other.id},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_cannot_add_duplicate_admin(self):
        self.authenticate(self.admin)

        response = self.client.post(
            reverse("provider-admins", args=[self.provider.id]),
            {"user_id": self.admin.id},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.data["detail"], "user is already a provider admin.")

    def test_cannot_add_unknown_user(self):
        self.authenticate(self.admin)

        response = self.client.post(
            reverse("provider-admins", args=[self.provider.id]),
            {"email": "missing@example.com"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_provider_admin_removes_admin(self):
        ProviderAdmin.objects.create(provider=self.provider, user=self.other)
        self.authenticate(self.admin)

        response = self.client.delete(
            f"{reverse('provider-admins', args=[self.provider.id])}"
            f"?user_id={self.other.id}"
        )

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(
            ProviderAdmin.objects.filter(
                provider=self.provider, user=self.other
            ).exists()
        )

    def test_cannot_remove_last_admin(self):
        self.authenticate(self.admin)

        response = self.client.delete(
            f"{reverse('provider-admins', args=[self.provider.id])}"
            f"?user_id={self.admin.id}"
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(
            response.data["detail"],
            "provider must keep at least one admin.",
        )
        self.assertTrue(
            ProviderAdmin.objects.filter(
                provider=self.provider, user=self.admin
            ).exists()
        )

    def test_cannot_remove_non_admin_user(self):
        self.authenticate(self.admin)

        response = self.client.delete(
            f"{reverse('provider-admins', args=[self.provider.id])}"
            f"?user_id={self.other.id}"
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_non_admin_cannot_remove_admin(self):
        outsider = self.create_user(email="outsider@example.com", username="outsider")
        self.authenticate(outsider)

        response = self.client.delete(
            f"{reverse('provider-admins', args=[self.provider.id])}"
            f"?user_id={self.admin.id}"
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


class ProviderSpecialtyManagementTests(ProviderTestBase):
    def setUp(self):
        self.admin = self.create_user(email="admin@example.com", username="admin")
        self.provider = self.create_provider(self.admin)
        self.other = self.create_user(email="other@example.com", username="other")
        self.service = Service.objects.create(
            name="House cleaning",
            category=Service.Category.CLEANING_ORGANIZATION,
            description="Cleaning services.",
        )
        self.second_service = Service.objects.create(
            name="Gardening",
            category=Service.Category.BACKYARD_OUTDOOR,
        )

    def test_specialties_are_publicly_listed(self):
        ProviderSpecialty.objects.create(
            provider=self.provider, service=self.service
        )
        self.client.force_authenticate(user=None)

        response = self.client.get(
            reverse("provider-specialties", args=[self.provider.id])
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["service"], self.service.id)
        self.assertEqual(response.data[0]["service_id"], self.service.id)
        self.assertEqual(response.data[0]["service_name"], "House cleaning")

    def test_provider_admin_adds_multiple_specialties(self):
        self.authenticate(self.admin)

        first = self.client.post(
            reverse("provider-specialties", args=[self.provider.id]),
            {"service_id": self.service.id},
            format="json",
        )
        second = self.client.post(
            reverse("provider-specialties", args=[self.provider.id]),
            {"service": self.second_service.name},
            format="json",
        )

        self.assertEqual(first.status_code, status.HTTP_201_CREATED)
        self.assertEqual(second.status_code, status.HTTP_201_CREATED)
        self.assertEqual(
            ProviderSpecialty.objects.filter(provider=self.provider).count(), 2
        )

    def test_cannot_add_duplicate_or_unknown_specialty(self):
        ProviderSpecialty.objects.create(
            provider=self.provider, service=self.service
        )
        self.authenticate(self.admin)

        duplicate = self.client.post(
            reverse("provider-specialties", args=[self.provider.id]),
            {"service_id": self.service.id},
            format="json",
        )
        unknown = self.client.post(
            reverse("provider-specialties", args=[self.provider.id]),
            {"service_id": 99999},
            format="json",
        )

        self.assertEqual(duplicate.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(unknown.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(ProviderSpecialty.objects.count(), 1)

    def test_unauthorized_user_cannot_modify_specialties(self):
        self.authenticate(self.other)

        add = self.client.post(
            reverse("provider-specialties", args=[self.provider.id]),
            {"service_id": self.service.id},
            format="json",
        )
        self.authenticate(None)
        self.assertEqual(add.status_code, status.HTTP_403_FORBIDDEN)

        add = self.client.post(
            reverse("provider-specialties", args=[self.provider.id]),
            {"service_id": self.service.id},
            format="json",
        )
        self.assertEqual(add.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(ProviderSpecialty.objects.count(), 0)

    def test_provider_admin_removes_specialty(self):
        specialty = ProviderSpecialty.objects.create(
            provider=self.provider, service=self.service
        )
        self.authenticate(self.admin)

        response = self.client.delete(
            f"{reverse('provider-specialties', args=[self.provider.id])}"
            f"?service_id={self.service.id}"
        )

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(ProviderSpecialty.objects.filter(pk=specialty.id).exists())

    def test_removing_missing_specialty_returns_404(self):
        self.authenticate(self.admin)

        response = self.client.delete(
            f"{reverse('provider-specialties', args=[self.provider.id])}"
            f"?service_id={self.service.id}"
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_non_admin_cannot_remove_specialty(self):
        ProviderSpecialty.objects.create(
            provider=self.provider, service=self.service
        )
        self.authenticate(self.other)

        response = self.client.delete(
            f"{reverse('provider-specialties', args=[self.provider.id])}"
            f"?service_id={self.service.id}"
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(ProviderSpecialty.objects.count(), 1)


class ProviderServiceAreaManagementTests(ProviderTestBase):
    def setUp(self):
        self.admin = self.create_user(email="admin@example.com", username="admin")
        self.provider = self.create_provider(self.admin)
        self.other = self.create_user(email="other@example.com", username="other")

    def test_service_areas_are_publicly_listed(self):
        ProviderServiceArea.objects.create(
            provider=self.provider, city="Sao Paulo", state="SP"
        )
        self.client.force_authenticate(user=None)

        response = self.client.get(
            reverse("provider-service-areas", args=[self.provider.id])
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["city"], "Sao Paulo")
        self.assertEqual(response.data[0]["state"], "SP")

    def test_provider_admin_adds_and_removes_service_area(self):
        self.authenticate(self.admin)

        add = self.client.post(
            reverse("provider-service-areas", args=[self.provider.id]),
            {"city": "Sao Paulo", "state": "sp"},
            format="json",
        )
        self.assertEqual(add.status_code, status.HTTP_201_CREATED)
        self.assertEqual(add.data["state"], "SP")
        self.assertEqual(ProviderServiceArea.objects.count(), 1)

        remove = self.client.delete(
            f"{reverse('provider-service-areas', args=[self.provider.id])}"
            "?city=Sao%20Paulo&state=SP"
        )
        self.assertEqual(remove.status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(ProviderServiceArea.objects.count(), 0)

    def test_duplicate_and_invalid_service_areas_are_rejected(self):
        ProviderServiceArea.objects.create(
            provider=self.provider, city="Sao Paulo", state="SP"
        )
        self.authenticate(self.admin)

        duplicate = self.client.post(
            reverse("provider-service-areas", args=[self.provider.id]),
            {"city": "sao paulo", "state": "sp"},
            format="json",
        )
        invalid = self.client.post(
            reverse("provider-service-areas", args=[self.provider.id]),
            {"city": "Rio de Janeiro", "state": "Rio"},
            format="json",
        )
        missing = self.client.post(
            reverse("provider-service-areas", args=[self.provider.id]),
            {"state": "RJ"},
            format="json",
        )

        self.assertEqual(duplicate.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(invalid.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(missing.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(ProviderServiceArea.objects.count(), 1)

    def test_unauthorized_user_cannot_modify_service_areas(self):
        ProviderServiceArea.objects.create(
            provider=self.provider, city="Sao Paulo", state="SP"
        )
        self.authenticate(self.other)

        add = self.client.post(
            reverse("provider-service-areas", args=[self.provider.id]),
            {"city": "Rio de Janeiro", "state": "RJ"},
            format="json",
        )
        remove = self.client.delete(
            f"{reverse('provider-service-areas', args=[self.provider.id])}"
            "?city=Sao%20Paulo&state=SP"
        )

        self.assertEqual(add.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(remove.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(ProviderServiceArea.objects.count(), 1)

    def test_provider_detail_includes_specialties_and_service_areas(self):
        ProviderServiceArea.objects.create(
            provider=self.provider, city="Sao Paulo", state="SP"
        )
        self.client.force_authenticate(user=None)

        response = self.client.get(
            reverse("provider-detail", args=[self.provider.id])
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["specialties"], [])
        self.assertEqual(len(response.data["service_areas"]), 1)
