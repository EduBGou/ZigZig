from datetime import timedelta

from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from rest_framework import status

from .models import (
    Bid,
    ProviderServiceArea,
    ProviderSpecialty,
    Service,
    ServiceRequest,
)
from .tests import ServiceRequestTestBase


class MarketplaceRequestSearchTests(ServiceRequestTestBase):
    def url(self):
        return reverse("marketplace-requests")

    def other_service(self):
        return Service.objects.create(
            name="Gardening",
            category=Service.Category.BACKYARD_OUTDOOR,
            description="Garden maintenance.",
        )

    def test_search_requires_authentication(self):
        self.authenticate(None)

        response = self.client.get(self.url())

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_any_authenticated_user_can_browse_without_provider_context(self):
        matching = self.create_request()
        self.authenticate(self.other_client)

        response = self.client.get(self.url())

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["id"], matching.id)

    def test_only_matching_requires_provider_context(self):
        self.authenticate(self.other_client)

        response = self.client.get(self.url(), {"only_matching": "true"})

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_default_returns_all_eligible_requests(self):
        matching = self.create_request()
        other_service = self.other_service()
        other = self.create_request(
            service=other_service.id,
            title="Garden work",
            city="Rio de Janeiro",
            state="RJ",
        )
        self.authenticate(self.provider_admin)

        response = self.client.get(self.url())

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 2)
        ids = {item["id"] for item in response.data["results"]}
        self.assertEqual(ids, {matching.id, other.id})

    def test_only_matching_requires_specialty_and_service_area(self):
        ProviderSpecialty.objects.create(provider=self.provider, service=self.service)
        ProviderServiceArea.objects.create(
            provider=self.provider, city="Sao Paulo", state="SP"
        )
        matching = self.create_request()
        other_service = self.other_service()
        self.create_request(
            service=other_service.id,
            title="Other specialty",
            city="Sao Paulo",
            state="SP",
        )
        self.create_request(
            title="Other area",
            city="Rio de Janeiro",
            state="RJ",
        )
        self.create_request(
            service=other_service.id,
            title="Other both",
            city="Rio de Janeiro",
            state="RJ",
        )
        self.authenticate(self.provider_admin)

        response = self.client.get(self.url(), {"only_matching": "true"})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["id"], matching.id)

    def test_only_matching_is_combined_with_explicit_filters(self):
        ProviderSpecialty.objects.create(provider=self.provider, service=self.service)
        ProviderServiceArea.objects.create(
            provider=self.provider, city="Sao Paulo", state="SP"
        )
        matching = self.create_request()
        other_service = self.other_service()
        self.create_request(
            service=other_service.id,
            title="Not my specialty",
            city="Sao Paulo",
            state="SP",
        )
        self.authenticate(self.provider_admin)

        filtered_out = self.client.get(
            self.url(),
            {"only_matching": "true", "services": other_service.id},
        )
        combined = self.client.get(
            self.url(),
            {
                "only_matching": "true",
                "cities": "Sao Paulo",
                "states": "SP",
                "search": "apartment",
            },
        )

        self.assertEqual(filtered_out.status_code, status.HTTP_200_OK)
        self.assertEqual(filtered_out.data["count"], 0)
        self.assertEqual(combined.status_code, status.HTTP_200_OK)
        self.assertEqual(combined.data["count"], 1)
        self.assertEqual(combined.data["results"][0]["id"], matching.id)

    def test_explicit_filters_apply_without_a_mode(self):
        other_service = self.other_service()
        wanted_service = self.create_request(
            service=other_service.id,
            title="Wanted service",
            city="Rio de Janeiro",
            state="RJ",
        )
        self.create_request(
            service=other_service.id,
            title="Wrong area",
            city="Sao Paulo",
            state="SP",
        )
        self.create_request(
            title="Wrong service",
            city="Rio de Janeiro",
            state="RJ",
        )
        self.create_request(
            service=other_service.id,
            title="Cross location",
            city="Sao Paulo",
            state="RJ",
        )
        self.authenticate(self.provider_admin)

        response = self.client.get(
            self.url(),
            {
                "services": f"{other_service.id}",
                "cities": "Rio de Janeiro,Sao Paulo",
                "states": "SP,RJ",
            },
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        ids = {item["id"] for item in response.data["results"]}
        self.assertIn(wanted_service.id, ids)
        self.assertEqual(len(ids), 3)
        self.assertNotIn(
            ServiceRequest.objects.get(title="Wrong service").id, ids
        )

        cross = self.client.get(
            self.url(),
            {
                "cities": "Sao Paulo",
                "states": "SP",
            },
        )
        self.assertEqual(cross.status_code, status.HTTP_200_OK)
        cross_ids = {item["id"] for item in cross.data["results"]}
        self.assertNotIn(
            ServiceRequest.objects.get(title="Cross location").id, cross_ids
        )
        self.assertIn(
            ServiceRequest.objects.get(title="Wrong area").id, cross_ids
        )

    def test_single_value_filters_and_budget(self):
        other_service = self.other_service()
        default = self.create_request()
        garden = self.create_request(
            service=other_service.id,
            title="Garden work",
            city="Rio de Janeiro",
            state="RJ",
            neighborhood="Centro",
            budget_min="500.00",
            budget_max="800.00",
        )
        self.authenticate(self.provider_admin)

        by_service = self.client.get(
            self.url(),
            {"service": self.service.id, "city": "Sao Paulo", "state": "sp"},
        )
        by_service_name = self.client.get(self.url(), {"service": "Gardening"})
        by_category = self.client.get(
            self.url(), {"category": Service.Category.BACKYARD_OUTDOOR}
        )
        by_neighborhood = self.client.get(self.url(), {"neighborhood": "pin"})
        by_min_budget = self.client.get(self.url(), {"min_budget": "700"})
        by_max_budget = self.client.get(self.url(), {"max_budget": "100"})

        self.assertEqual(
            [item["id"] for item in by_service.data["results"]], [default.id]
        )
        self.assertEqual(
            [item["id"] for item in by_service_name.data["results"]], [garden.id]
        )
        self.assertEqual(
            [item["id"] for item in by_category.data["results"]], [garden.id]
        )
        self.assertEqual(
            [item["id"] for item in by_neighborhood.data["results"]], [default.id]
        )
        self.assertEqual(
            [item["id"] for item in by_min_budget.data["results"]], [garden.id]
        )
        self.assertEqual(by_max_budget.data["results"], [])

    def test_text_search_matches_service_title_request_fields_and_area(self):
        self.create_request(
            title="Sao Paulo job",
            description="living room",
            city="Sao Paulo",
            state="SP",
        )
        by_service = self.create_request(
            service=self.other_service().id,
            title="Other",
            description="Other",
            city="Curitiba",
            state="PR",
        )
        by_description = self.create_request(
            title="Another",
            description="Needs house cleaning help",
            city="Curitiba",
            state="PR",
        )
        self.authenticate(self.provider_admin)

        for term, expected_ids in [
            ("Gardening", {by_service.id}),
            ("Sao Paulo", {ServiceRequest.objects.get(title="Sao Paulo job").id}),
            ("help", {by_description.id}),
            ("SP", {ServiceRequest.objects.get(title="Sao Paulo job").id}),
        ]:
            response = self.client.get(self.url(), {"search": term})
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(
                {item["id"] for item in response.data["results"]},
                expected_ids,
                msg=f"term={term!r}",
            )

    def test_search_is_combined_with_filters_using_and(self):
        other_service = self.other_service()
        wanted = self.create_request(
            service=other_service.id,
            title="Special request",
            city="Sao Paulo",
            state="SP",
        )
        self.create_request(
            service=other_service.id,
            title="Different wording",
            city="Sao Paulo",
            state="SP",
        )
        self.authenticate(self.provider_admin)

        response = self.client.get(
            self.url(),
            {
                "services": other_service.id,
                "cities": "Sao Paulo",
                "states": "SP",
                "search": "Special",
            },
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["id"], wanted.id)

    def test_excludes_provider_own_requests_and_ineligible_requests(self):
        own = self.create_request(user=self.provider_admin)
        open_request = self.create_request()
        cancelled = self.create_request(title="Cancelled")
        expired = self.create_request(title="Expired")
        awarded = self.create_request(title="Awarded")

        self.authenticate(self.client_user)
        self.client.post(reverse("service-request-cancel", args=[cancelled.id]))
        ServiceRequest.objects.filter(pk=expired.id).update(
            expires_at=timezone.now() - timedelta(hours=1)
        )
        ServiceRequest.objects.filter(pk=awarded.id).update(
            status=ServiceRequest.Status.AWARDED
        )

        self.authenticate(self.provider_admin)
        response = self.client.get(self.url())

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [item["id"] for item in response.data["results"]], [open_request.id]
        )
        self.assertNotIn(
            own.id, [item["id"] for item in response.data["results"]]
        )

    def test_results_omit_exact_address_and_include_required_fields(self):
        service_request = self.create_request()
        self.authenticate(self.provider_admin)

        response = self.client.get(self.url())

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        result = response.data["results"][0]
        self.assertEqual(result["id"], service_request.id)
        self.assertEqual(result["title"], service_request.title)
        self.assertEqual(result["description"], service_request.description)
        self.assertEqual(result["service_name"], self.service.name)
        self.assertEqual(result["city"], "Sao Paulo")
        self.assertEqual(result["state"], "SP")
        self.assertEqual(result["budget_max"], "300.00")
        self.assertNotIn("address_line", result)
        self.assertNotIn("postal_code", result)
        self.assertNotIn("latitude", result)

    def test_pagination(self):
        for index in range(3):
            self.create_request(title=f"Request {index}")
        self.authenticate(self.provider_admin)

        page1 = self.client.get(self.url(), {"page_size": 2, "page": 1})
        page2 = self.client.get(self.url(), {"page_size": 2, "page": 2})

        self.assertEqual(page1.status_code, status.HTTP_200_OK)
        self.assertEqual(page1.data["count"], 3)
        self.assertEqual(len(page1.data["results"]), 2)
        self.assertIsNotNone(page1.data["next"])
        self.assertEqual(page2.status_code, status.HTTP_200_OK)
        self.assertEqual(len(page2.data["results"]), 1)
        self.assertIsNotNone(page2.data["previous"])

    def test_validation_errors(self):
        self.authenticate(self.provider_admin)

        invalid_only_matching = self.client.get(
            self.url(), {"only_matching": "sometimes"}
        )
        invalid_service = self.client.get(self.url(), {"services": "99999"})
        invalid_service_format = self.client.get(self.url(), {"services": "abc"})
        invalid_provider = self.client.get(self.url(), {"provider": "abc"})
        invalid_budget = self.client.get(self.url(), {"min_budget": "abc"})
        invalid_page = self.client.get(self.url(), {"page": "abc"})
        invalid_page_size = self.client.get(self.url(), {"page_size": "0"})

        self.assertEqual(
            invalid_only_matching.status_code, status.HTTP_400_BAD_REQUEST
        )
        self.assertEqual(invalid_service.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            invalid_service_format.status_code, status.HTTP_400_BAD_REQUEST
        )
        self.assertEqual(invalid_provider.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(invalid_budget.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(invalid_page.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(invalid_page_size.status_code, status.HTTP_400_BAD_REQUEST)

    def test_legacy_search_aliases_are_removed(self):
        for name in (
            "service-request-search",
            "service-requests-search",
            "marketplace-request-search",
            "marketplace-requests-search",
            "request-search",
            "provider-request-search",
            "provider-service-request-search",
            "search-service-requests",
        ):
            with self.assertRaises(NoReverseMatch):
                reverse(name)

        response = self.client.get("/api/v1/service-requests/search")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
