from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from datetime import timedelta
import json

from .models import (
    Bid,
    Booking,
    Provider,
    ProviderAdmin,
    ProviderServiceArea,
    ProviderSpecialty,
    Service,
    ServiceRequest,
)

User = get_user_model()

PASSWORD = "Str0ng-Passw0rd!"


class AuthTestBase(APITestCase):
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


class RegisterTests(AuthTestBase):
    def test_register_creates_user_and_returns_tokens(self):
        response = self.client.post(
            reverse("register"),
            {
                "email": "New.Client@Example.com",
                "username": "newclient",
                "password": PASSWORD,
                "name": "New Client",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        user = User.objects.get(email="new.client@example.com")
        self.assertEqual(user.username, "newclient")
        self.assertEqual(response.data["user"]["email"], "new.client@example.com")
        self.assertEqual(response.data["user"]["username"], "newclient")
        self.assertIn("access", response.data)
        self.assertIn("refresh", response.data)

    def test_register_without_name_is_allowed(self):
        response = self.client.post(
            reverse("register"),
            {"email": "noname@example.com", "username": "noname", "password": PASSWORD},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(User.objects.get(email="noname@example.com").name, "")

    def test_register_requires_email_username_and_password(self):
        response = self.client.post(reverse("register"), {"email": ""}, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            response.data["detail"],
            "email, username and password are required.",
        )

    def test_register_requires_username(self):
        response = self.client.post(
            reverse("register"),
            {"email": "nousername@example.com", "password": PASSWORD},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            response.data["detail"],
            "email, username and password are required.",
        )
        self.assertFalse(User.objects.filter(email="nousername@example.com").exists())

    def test_register_rejects_invalid_username(self):
        response = self.client.post(
            reverse("register"),
            {"email": "bad@example.com", "username": "bad name!", "password": PASSWORD},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIsInstance(response.data["detail"], list)
        self.assertFalse(User.objects.filter(email="bad@example.com").exists())

    def test_register_rejects_weak_password(self):
        response = self.client.post(
            reverse("register"),
            {"email": "weak@example.com", "username": "weak", "password": "123"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIsInstance(response.data["detail"], list)
        self.assertFalse(User.objects.filter(email="weak@example.com").exists())

    def test_register_rejects_duplicate_email_case_insensitively(self):
        self.create_user(email="taken@example.com", username="owner")

        response = self.client.post(
            reverse("register"),
            {
                "email": "TAKEN@example.com",
                "username": "duplicate",
                "password": PASSWORD,
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.data["detail"], "email already registered.")
        self.assertEqual(User.objects.filter(email="taken@example.com").count(), 1)

    def test_register_rejects_duplicate_username_case_insensitively(self):
        self.create_user(email="owner@example.com", username="TakenName")

        response = self.client.post(
            reverse("register"),
            {
                "email": "other@example.com",
                "username": "takenname",
                "password": PASSWORD,
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.data["detail"], "username already taken.")
        self.assertFalse(User.objects.filter(email="other@example.com").exists())


class LoginTests(AuthTestBase):
    def test_login_returns_tokens(self):
        user = self.create_user()

        response = self.client.post(
            reverse("login"),
            {"email": "CLIENT@example.com", "password": PASSWORD},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("access", response.data)
        self.assertIn("refresh", response.data)
        self.assertEqual(
            RefreshToken(response.data["refresh"])["user_id"], str(user.id)
        )

    def test_login_rejects_wrong_password(self):
        self.create_user()

        response = self.client.post(
            reverse("login"),
            {"email": "client@example.com", "password": "wrong-password"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response.data["detail"], "invalid credentials.")

    def test_login_rejects_unknown_email(self):
        response = self.client.post(
            reverse("login"),
            {"email": "missing@example.com", "password": PASSWORD},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response.data["detail"], "invalid credentials.")

    def test_login_rejects_inactive_user(self):
        self.create_user(
            email="inactive@example.com", username="inactive", is_active=False
        )

        response = self.client.post(
            reverse("login"),
            {"email": "inactive@example.com", "password": PASSWORD},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


class RefreshTests(AuthTestBase):
    def test_refresh_returns_new_access_and_rotated_refresh(self):
        tokens = self.tokens_for(self.create_user())

        response = self.client.post(
            reverse("refresh"),
            {"refresh": tokens["refresh"]},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("access", response.data)
        self.assertIn("refresh", response.data)
        self.assertNotEqual(response.data["refresh"], tokens["refresh"])

    def test_refresh_requires_token(self):
        response = self.client.post(reverse("refresh"), {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_refresh_rejects_invalid_token(self):
        response = self.client.post(
            reverse("refresh"),
            {"refresh": "not-a-valid-token"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


class LogoutTests(AuthTestBase):
    def test_logout_blacklists_refresh_token(self):
        tokens = self.tokens_for(self.create_user())

        response = self.client.post(
            reverse("logout"),
            {"refresh": tokens["refresh"]},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["detail"], "logged out.")

        reuse = self.client.post(
            reverse("refresh"),
            {"refresh": tokens["refresh"]},
            format="json",
        )
        self.assertEqual(reuse.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_logout_requires_refresh_token(self):
        response = self.client.post(reverse("logout"), {}, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["detail"], "refresh token is required.")

    def test_logout_rejects_invalid_token(self):
        response = self.client.post(
            reverse("logout"),
            {"refresh": "not-a-valid-token"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["detail"], "invalid or expired refresh token.")


class CurrentUserTests(AuthTestBase):
    def test_me_requires_authentication(self):
        response = self.client.get(reverse("me"))

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_me_returns_current_user(self):
        user = self.create_user()
        tokens = self.tokens_for(user)

        response = self.client.get(
            reverse("me"),
            HTTP_AUTHORIZATION=f"Bearer {tokens['access']}",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.data,
            {"id": user.id, "email": user.email, "username": user.username},
        )

    def test_me_rejects_invalid_access_token(self):
        response = self.client.get(
            reverse("me"),
            HTTP_AUTHORIZATION="Bearer not-a-valid-token",
        )

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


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


class ServiceRequestCreationTests(ServiceRequestTestBase):
    def test_client_creates_request_with_location_windows_budget_and_expiry(self):
        self.authenticate(self.client_user)
        response = self.client.post(
            reverse("service-requests"),
            self.request_payload(),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        service_request = ServiceRequest.objects.get(pk=response.data["id"])
        self.assertEqual(service_request.client, self.client_user)
        self.assertEqual(service_request.service, self.service)
        self.assertEqual(
            service_request.address_line, "Rua dos Pinheiros, 123, apartment 45"
        )
        self.assertEqual(service_request.status, ServiceRequest.Status.OPEN)
        self.assertEqual(service_request.time_windows.count(), 1)
        self.assertEqual(response.data["address_line"], service_request.address_line)
        self.assertEqual(response.data["service_name"], self.service.name)
        self.assertEqual(len(response.data["time_windows"]), 1)

    def test_create_request_with_attachment(self):
        self.authenticate(self.client_user)
        payload = self.request_payload()
        payload["time_windows"] = json.dumps(payload["time_windows"])
        payload["attachments"] = [
            SimpleUploadedFile("photo.jpg", b"fake-image", content_type="image/jpeg")
        ]

        response = self.client.post(
            reverse("service-requests"), payload, format="multipart"
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        service_request = ServiceRequest.objects.get(pk=response.data["id"])
        self.assertEqual(service_request.attachments.count(), 1)
        self.assertEqual(response.data["attachments"][0]["caption"], "")

    def test_create_request_defaults_to_open_with_expiry(self):
        self.authenticate(self.client_user)
        payload = self.request_payload()
        payload.pop("expires_at")

        response = self.client.post(reverse("service-requests"), payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        service_request = ServiceRequest.objects.get(pk=response.data["id"])
        self.assertGreater(service_request.expires_at, timezone.now())

    def test_create_requires_authentication(self):
        self.authenticate(None)

        response = self.client.post(
            reverse("service-requests"), self.request_payload(), format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_create_rejects_invalid_budget_range(self):
        self.authenticate(self.client_user)

        response = self.client.post(
            reverse("service-requests"),
            self.request_payload(budget_min="500.00", budget_max="100.00"),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("budget_max", response.data)


class ServiceRequestManagementTests(ServiceRequestTestBase):
    def test_client_lists_only_own_requests(self):
        own = self.create_request()
        self.create_request(user=self.other_client, title="Someone else's request")

        self.authenticate(self.client_user)
        response = self.client.get(reverse("service-requests"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["id"], own.id)
        self.assertEqual(response.data[0]["address_line"], own.address_line)

    def test_client_inspects_own_request_and_received_bids(self):
        service_request = self.create_request()
        bid = self.submit_bid(service_request)

        self.authenticate(self.client_user)
        detail = self.client.get(
            reverse("service-request-detail", args=[service_request.id])
        )
        bids = self.client.get(
            reverse("service-request-bids", args=[service_request.id])
        )

        self.assertEqual(detail.status_code, status.HTTP_200_OK)
        self.assertEqual(detail.data["id"], service_request.id)
        self.assertEqual(len(detail.data["bids"]), 1)
        self.assertEqual(bids.status_code, status.HTTP_200_OK)
        self.assertEqual(len(bids.data), 1)
        self.assertEqual(bids.data[0]["id"], bid.id)

    def test_client_edits_open_request(self):
        service_request = self.create_request()
        self.authenticate(self.client_user)

        response = self.client.patch(
            reverse("service-request-detail", args=[service_request.id]),
            {"title": "Updated title", "budget_max": "400.00"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        service_request.refresh_from_db()
        self.assertEqual(service_request.title, "Updated title")
        self.assertEqual(str(service_request.budget_max), "400.00")

    def test_non_owner_cannot_edit_or_cancel_request(self):
        service_request = self.create_request()
        self.authenticate(self.other_client)

        edit = self.client.patch(
            reverse("service-request-detail", args=[service_request.id]),
            {"title": "Hijacked"},
            format="json",
        )
        cancel = self.client.post(
            reverse("service-request-cancel", args=[service_request.id])
        )

        self.assertEqual(edit.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(cancel.status_code, status.HTTP_403_FORBIDDEN)
        service_request.refresh_from_db()
        self.assertEqual(service_request.title, "Clean my apartment")
        self.assertEqual(service_request.status, ServiceRequest.Status.OPEN)

    def test_client_cancels_open_request_and_cannot_accept_existing_bid(self):
        service_request = self.create_request()
        bid = self.submit_bid(service_request)

        self.authenticate(self.client_user)
        cancel = self.client.post(
            reverse("service-request-cancel", args=[service_request.id])
        )
        accept = self.client.post(reverse("bid-accept", args=[bid.id]))

        self.assertEqual(cancel.status_code, status.HTTP_200_OK)
        self.assertEqual(cancel.data["status"], ServiceRequest.Status.CANCELLED)
        self.assertEqual(accept.status_code, status.HTTP_409_CONFLICT)
        service_request.refresh_from_db()
        self.assertEqual(service_request.status, ServiceRequest.Status.CANCELLED)

    def test_cancelled_request_cannot_receive_new_bids(self):
        service_request = self.create_request()
        self.authenticate(self.client_user)
        self.client.post(reverse("service-request-cancel", args=[service_request.id]))

        self.authenticate(self.provider_admin)
        response = self.client.post(
            reverse("service-request-bids", args=[service_request.id]),
            self.bid_payload(),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(Bid.objects.count(), 0)

    def test_cannot_edit_or_cancel_awarded_request(self):
        service_request = self.create_request()
        bid = self.submit_bid(service_request)
        self.authenticate(self.client_user)
        self.client.post(reverse("bid-accept", args=[bid.id]))

        edit = self.client.patch(
            reverse("service-request-detail", args=[service_request.id]),
            {"title": "Too late"},
            format="json",
        )
        cancel = self.client.post(
            reverse("service-request-cancel", args=[service_request.id])
        )

        self.assertEqual(edit.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(cancel.status_code, status.HTTP_409_CONFLICT)

    def test_status_history_is_recorded(self):
        service_request = self.create_request()
        self.authenticate(self.client_user)
        self.client.post(reverse("service-request-cancel", args=[service_request.id]))

        response = self.client.get(
            reverse("service-request-history", args=[service_request.id])
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        statuses = [
            (entry["previous_status"], entry["new_status"]) for entry in response.data
        ]
        self.assertIn(("", ServiceRequest.Status.OPEN), statuses)
        self.assertIn(
            (ServiceRequest.Status.OPEN, ServiceRequest.Status.CANCELLED), statuses
        )


class ServiceRequestMarketplaceTests(ServiceRequestTestBase):
    def test_provider_sees_approximate_location_but_not_exact_address(self):
        service_request = self.create_request()
        self.authenticate(self.provider_admin)

        listing = self.client.get(reverse("marketplace-requests"))
        detail = self.client.get(
            reverse("marketplace-request-detail", args=[service_request.id])
        )

        self.assertEqual(listing.status_code, status.HTTP_200_OK)
        self.assertEqual(len(listing.data["results"]), 1)
        self.assertEqual(listing.data["results"][0]["neighborhood"], "Pinheiros")
        self.assertNotIn("address_line", listing.data["results"][0])
        self.assertNotIn("postal_code", listing.data["results"][0])
        self.assertNotIn("latitude", listing.data["results"][0])

        self.assertEqual(detail.status_code, status.HTTP_200_OK)
        self.assertEqual(detail.data["city"], "Sao Paulo")
        self.assertNotIn("address_line", detail.data)
        self.assertNotIn("exact_address", detail.data)
        self.assertNotIn("bids", detail.data)

    def test_exact_address_is_revealed_only_after_bid_acceptance(self):
        service_request = self.create_request()
        bid = self.submit_bid(service_request)

        self.authenticate(self.client_user)
        accept = self.client.post(reverse("bid-accept", args=[bid.id]))
        self.assertEqual(accept.status_code, status.HTTP_200_OK)

        self.authenticate(self.provider_admin)
        detail = self.client.get(
            reverse("marketplace-request-detail", args=[service_request.id])
        )
        bid_detail = self.client.get(reverse("bid-detail", args=[bid.id]))

        self.assertEqual(detail.status_code, status.HTTP_200_OK)
        self.assertEqual(detail.data["address_line"], service_request.address_line)
        self.assertEqual(detail.data["postal_code"], service_request.postal_code)
        self.assertEqual(detail.data["latitude"], str(service_request.latitude))
        self.assertEqual(bid_detail.status_code, status.HTTP_200_OK)
        self.assertEqual(bid_detail.data["address_line"], service_request.address_line)
        self.assertEqual(bid_detail.data["exact_address"], service_request.address_line)

    def test_non_awarded_provider_never_sees_exact_address(self):
        service_request = self.create_request()
        bid = self.submit_bid(service_request)
        self.authenticate(self.client_user)
        self.client.post(reverse("bid-accept", args=[bid.id]))

        other_admin = self.create_user(
            email="otherprovider@example.com", username="otherprovider"
        )
        other_provider = self.create_provider(
            other_admin, name="Other Provider", description="Other services."
        )
        self.assertNotEqual(other_provider, self.provider)
        self.authenticate(other_admin)

        detail = self.client.get(
            reverse("marketplace-request-detail", args=[service_request.id])
        )
        self.assertEqual(detail.status_code, status.HTTP_200_OK)
        self.assertNotIn("address_line", detail.data)
        self.assertNotIn("exact_address", detail.data)

    def test_marketplace_excludes_cancelled_and_expired_requests(self):
        cancelled = self.create_request()
        expired = self.create_request(title="Expired request")
        ServiceRequest.objects.filter(pk=expired.id).update(
            expires_at=timezone.now() - timedelta(hours=1)
        )
        self.authenticate(self.client_user)
        self.client.post(reverse("service-request-cancel", args=[cancelled.id]))

        self.authenticate(self.provider_admin)
        response = self.client.get(reverse("marketplace-requests"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["results"], [])
        expired.refresh_from_db()
        self.assertEqual(expired.status, ServiceRequest.Status.EXPIRED)

    def test_marketplace_filters_by_service_and_location(self):
        matching = self.create_request()
        other_service = Service.objects.create(
            name="Gardening", category=Service.Category.BACKYARD_OUTDOOR
        )
        self.create_request(
            service=other_service.id,
            title="Garden work",
            city="Rio de Janeiro",
            state="RJ",
        )
        self.authenticate(self.provider_admin)

        response = self.client.get(
            reverse("marketplace-requests"),
            {"service": self.service.id, "city": "Sao Paulo", "state": "SP"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data["results"]), 1)
        self.assertEqual(response.data["results"][0]["id"], matching.id)


class ServiceRequestExpirationTests(ServiceRequestTestBase):
    def test_expired_request_is_closed_and_cannot_receive_bids(self):
        service_request = self.create_request()
        ServiceRequest.objects.filter(pk=service_request.id).update(
            expires_at=timezone.now() - timedelta(minutes=1)
        )

        self.authenticate(self.client_user)
        detail = self.client.get(
            reverse("service-request-detail", args=[service_request.id])
        )
        self.assertEqual(detail.status_code, status.HTTP_200_OK)
        self.assertEqual(detail.data["status"], ServiceRequest.Status.EXPIRED)

        self.authenticate(self.provider_admin)
        bid_response = self.client.post(
            reverse("service-request-bids", args=[service_request.id]),
            self.bid_payload(),
            format="json",
        )

        self.assertEqual(bid_response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(Bid.objects.count(), 0)

    def test_expired_request_cannot_be_cancelled_or_edited(self):
        service_request = self.create_request()
        ServiceRequest.objects.filter(pk=service_request.id).update(
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        self.authenticate(self.client_user)

        edit = self.client.patch(
            reverse("service-request-detail", args=[service_request.id]),
            {"title": "Changed"},
            format="json",
        )
        cancel = self.client.post(
            reverse("service-request-cancel", args=[service_request.id])
        )

        self.assertEqual(edit.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(cancel.status_code, status.HTTP_409_CONFLICT)


class BidReviewTests(ServiceRequestTestBase):
    def test_edit_after_bid_marks_bid_as_requiring_provider_review(self):
        service_request = self.create_request()
        bid = self.submit_bid(service_request)

        self.authenticate(self.client_user)
        edit = self.client.patch(
            reverse("service-request-detail", args=[service_request.id]),
            {"description": "The scope grew: please also clean the kitchen."},
            format="json",
        )
        accept = self.client.post(reverse("bid-accept", args=[bid.id]))

        self.assertEqual(edit.status_code, status.HTTP_200_OK)
        self.assertEqual(edit.data["version"], 2)
        bid.refresh_from_db()
        service_request.refresh_from_db()
        self.assertTrue(bid.requires_review)
        self.assertEqual(bid.status, Bid.Status.REQUIRES_REVIEW)
        self.assertEqual(bid.request_version, 1)
        self.assertEqual(service_request.version, 2)
        self.assertEqual(accept.status_code, status.HTTP_409_CONFLICT)

    def test_provider_reviews_updated_requirements_then_bid_can_be_accepted(self):
        service_request = self.create_request()
        bid = self.submit_bid(service_request)
        self.authenticate(self.client_user)
        self.client.patch(
            reverse("service-request-detail", args=[service_request.id]),
            {"title": "Updated requirements"},
            format="json",
        )

        self.authenticate(self.provider_admin)
        review = self.client.post(reverse("bid-review", args=[bid.id]))

        self.assertEqual(review.status_code, status.HTTP_200_OK)
        self.assertEqual(review.data["status"], Bid.Status.SUBMITTED)
        self.assertFalse(review.data["requires_review"])
        bid.refresh_from_db()
        service_request.refresh_from_db()
        self.assertEqual(bid.request_version, service_request.version)

        self.authenticate(self.client_user)
        accept = self.client.post(reverse("bid-accept", args=[bid.id]))
        self.assertEqual(accept.status_code, status.HTTP_200_OK)
        self.assertEqual(accept.data["status"], Bid.Status.ACCEPTED)

    def test_provider_can_revise_bid_after_request_edit(self):
        service_request = self.create_request()
        original_bid = self.submit_bid(service_request)
        self.authenticate(self.client_user)
        self.client.patch(
            reverse("service-request-detail", args=[service_request.id]),
            {"title": "New requirements"},
            format="json",
        )

        self.authenticate(self.provider_admin)
        revise = self.client.post(
            reverse("bid-revise", args=[original_bid.id]),
            {"price": "275.00", "message": "Updated for the new scope."},
            format="json",
        )

        self.assertEqual(revise.status_code, status.HTTP_201_CREATED)
        original_bid.refresh_from_db()
        service_request.refresh_from_db()
        revised = Bid.objects.get(pk=revise.data["id"])
        self.assertEqual(original_bid.status, Bid.Status.SUPERSEDED)
        self.assertEqual(revised.version, 2)
        self.assertEqual(revised.request_version, service_request.version)
        self.assertFalse(revised.requires_review)

        self.authenticate(self.client_user)
        accept = self.client.post(reverse("bid-accept", args=[revised.id]))
        self.assertEqual(accept.status_code, status.HTTP_200_OK)

    def test_outdated_bid_cannot_be_accepted_even_if_review_flag_is_cleared(self):
        service_request = self.create_request()
        bid = self.submit_bid(service_request)
        self.authenticate(self.client_user)
        self.client.patch(
            reverse("service-request-detail", args=[service_request.id]),
            {"title": "New requirements"},
            format="json",
        )
        Bid.objects.filter(pk=bid.id).update(
            status=Bid.Status.SUBMITTED, requires_review=False
        )

        accept = self.client.post(reverse("bid-accept", args=[bid.id]))

        self.assertEqual(accept.status_code, status.HTTP_409_CONFLICT)

    def test_bid_snapshot_is_not_modified_by_request_edit(self):
        service_request = self.create_request()
        bid = self.submit_bid(service_request, price="220.00")
        self.authenticate(self.client_user)
        self.client.patch(
            reverse("service-request-detail", args=[service_request.id]),
            {"budget_max": "900.00", "description": "Much larger scope."},
            format="json",
        )

        bid.refresh_from_db()
        self.assertEqual(str(bid.price), "220.00")
        self.assertEqual(bid.conditions, "Materials included.")
        self.assertEqual(bid.warranty_terms, "90 days.")


class BidSubmissionTests(ServiceRequestTestBase):
    def test_provider_admin_submits_bid(self):
        service_request = self.create_request()
        bid = self.submit_bid(service_request)

        self.assertEqual(bid.service_request, service_request)
        self.assertEqual(bid.provider, self.provider)
        self.assertEqual(bid.request_version, service_request.version)
        self.assertEqual(bid.status, Bid.Status.SUBMITTED)

    def test_non_admin_cannot_submit_bid(self):
        service_request = self.create_request()
        self.authenticate(self.other_client)

        response = self.client.post(
            reverse("service-request-bids", args=[service_request.id]),
            self.bid_payload(),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(Bid.objects.count(), 0)

    def test_provider_cannot_have_two_active_bids_for_same_request(self):
        service_request = self.create_request()
        self.submit_bid(service_request)

        self.authenticate(self.provider_admin)
        response = self.client.post(
            reverse("service-request-bids", args=[service_request.id]),
            self.bid_payload(price="250.00"),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(Bid.objects.count(), 1)

    def test_bid_can_be_submitted_through_bids_endpoint(self):
        service_request = self.create_request()
        self.authenticate(self.provider_admin)

        response = self.client.post(
            reverse("bids"),
            {**self.bid_payload(), "service_request": service_request.id},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["service_request"], service_request.id)

    def test_fixed_bid_requires_price(self):
        service_request = self.create_request()
        self.authenticate(self.provider_admin)

        response = self.client.post(
            reverse("service-request-bids", args=[service_request.id]),
            self.bid_payload(price=None),
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("price", response.data)

    def test_bid_withdrawal_prevents_acceptance(self):
        service_request = self.create_request()
        bid = self.submit_bid(service_request)
        self.authenticate(self.provider_admin)
        withdraw = self.client.post(reverse("bid-withdraw", args=[bid.id]))
        self.assertEqual(withdraw.status_code, status.HTTP_200_OK)

        self.authenticate(self.client_user)
        accept = self.client.post(reverse("bid-accept", args=[bid.id]))
        self.assertEqual(accept.status_code, status.HTTP_409_CONFLICT)
        bid.refresh_from_db()
        self.assertEqual(bid.status, Bid.Status.WITHDRAWN)

    def test_acceptance_rejects_competing_bids_and_creates_booking(self):
        service_request = self.create_request()
        winning = self.submit_bid(service_request)

        second_admin = self.create_user(
            email="secondprovider@example.com", username="secondprovider"
        )
        second_provider = self.create_provider(
            second_admin, name="Second Provider", description="Second services."
        )
        self.authenticate(second_admin)
        second_response = self.client.post(
            reverse("service-request-bids", args=[service_request.id]),
            self.bid_payload(provider_id=second_provider.id, price="210.00"),
            format="json",
        )
        self.assertEqual(second_response.status_code, status.HTTP_201_CREATED)
        losing = Bid.objects.get(pk=second_response.data["id"])

        self.authenticate(self.client_user)
        accept = self.client.post(reverse("bid-accept", args=[winning.id]))

        self.assertEqual(accept.status_code, status.HTTP_200_OK)
        winning.refresh_from_db()
        losing.refresh_from_db()
        service_request.refresh_from_db()
        self.assertEqual(winning.status, Bid.Status.ACCEPTED)
        self.assertEqual(losing.status, Bid.Status.REJECTED)
        self.assertEqual(service_request.status, ServiceRequest.Status.AWARDED)
        self.assertTrue(Booking.objects.filter(bid=winning).exists())

    def test_only_request_owner_can_accept_or_reject_bids(self):
        service_request = self.create_request()
        bid = self.submit_bid(service_request)
        self.authenticate(self.other_client)

        accept = self.client.post(reverse("bid-accept", args=[bid.id]))
        reject = self.client.post(reverse("bid-reject", args=[bid.id]))

        self.assertEqual(accept.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(reject.status_code, status.HTTP_403_FORBIDDEN)
        bid.refresh_from_db()
        self.assertEqual(bid.status, Bid.Status.SUBMITTED)

    def test_client_rejects_bid(self):
        service_request = self.create_request()
        bid = self.submit_bid(service_request)
        self.authenticate(self.client_user)

        response = self.client.post(reverse("bid-reject", args=[bid.id]))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        bid.refresh_from_db()
        self.assertEqual(bid.status, Bid.Status.REJECTED)
        service_request.refresh_from_db()
        self.assertEqual(service_request.status, ServiceRequest.Status.OPEN)

class OpenAPIDocumentationTests(APITestCase):
    def test_openapi_schema_is_served(self):
        response = self.client.get(reverse("schema"), HTTP_ACCEPT="application/json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        schema = response.json()
        self.assertTrue(schema["openapi"].startswith("3."))
        self.assertIn("/api/v1/service-requests", schema["paths"])
        self.assertIn("/api/v1/marketplace/requests", schema["paths"])
        self.assertIn("/api/v1/bids/{id}/accept", schema["paths"])
        tag_names = [tag["name"] for tag in schema["tags"]]
        self.assertEqual(
            tag_names,
            [
                "Authentication",
                "Users",
                "Providers",
                "Marketplace",
                "Service requests",
                "Bids",
            ],
        )

    def test_schema_documents_requests_bids_and_enums(self):
        response = self.client.get(reverse("schema"), HTTP_ACCEPT="application/json")
        schema = response.json()

        create_request = schema["paths"]["/api/v1/service-requests"]["post"]
        self.assertIn("requestBody", create_request)
        self.assertIn("201", create_request["responses"])

        accept_bid = schema["paths"]["/api/v1/bids/{id}/accept"]["post"]
        self.assertIn("409", accept_bid["responses"])

        schemas = schema["components"]["schemas"]
        self.assertIn("ServiceRequestStatusEnum", schemas)
        self.assertIn("BidStatusEnum", schemas)
        self.assertIn("jwtAuth", schema["components"]["securitySchemes"])

    def test_swagger_ui_and_redoc_are_served(self):
        swagger = self.client.get(reverse("swagger-ui"))
        redoc = self.client.get(reverse("redoc"))

        self.assertEqual(swagger.status_code, status.HTTP_200_OK)
        self.assertIn("swagger-ui", swagger.content.decode().lower())
        self.assertEqual(redoc.status_code, status.HTTP_200_OK)
        self.assertIn("redoc", redoc.content.decode().lower())

