from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from .models import Provider, ProviderAdmin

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
        self.assertEqual(RefreshToken(response.data["refresh"])["user_id"], str(user.id))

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
        self.create_user(email="inactive@example.com", username="inactive", is_active=False)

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

        response = self.client.get(
            reverse("provider-admins", args=[self.provider.id])
        )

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
