from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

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
