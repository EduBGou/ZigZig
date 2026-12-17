"""Bid submission, revision, review, acceptance and rejection tests."""

from django.urls import reverse
from rest_framework import status

from ..models import Bid, Booking, ServiceRequest
from .common import ServiceRequestTestBase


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
