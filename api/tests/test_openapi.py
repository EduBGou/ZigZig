"""OpenAPI schema, Swagger UI and ReDoc tests."""

from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase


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
                "Notifications",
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
