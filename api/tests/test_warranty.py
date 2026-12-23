"""Warranty terms, completion-based expiry, claims and notifications tests."""

from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from ..models import (
    Bid,
    Booking,
    Notification,
    Quote,
    WarrantyClaim,
)
from .common import ServiceRequestTestBase


class WarrantyTestBase(ServiceRequestTestBase):
    def create_accepted_booking(self, warranty_days=90, **bid_overrides):
        service_request = self.create_request()
        bid = self.submit_bid(
            service_request,
            warranty_days=warranty_days,
            warranty_terms="Parts and labour covered.",
            **bid_overrides,
        )
        self.authenticate(self.client_user)
        accept = self.client.post(reverse("bid-accept", args=[bid.id]))
        self.assertEqual(accept.status_code, status.HTTP_200_OK)
        booking = Booking.objects.get(bid=bid, kind=Booking.Kind.EXECUTION)
        return service_request, bid, booking

    def complete_booking(self, booking):
        self.authenticate(self.provider_admin)
        mark = self.client.post(reverse("booking-mark-complete", args=[booking.id]))
        self.assertEqual(mark.status_code, status.HTTP_200_OK)
        self.authenticate(self.client_user)
        confirm = self.client.post(
            reverse("booking-confirm-completion", args=[booking.id])
        )
        self.assertEqual(confirm.status_code, status.HTTP_200_OK)
        booking.refresh_from_db()
        return confirm

    def open_claim(self, booking, **extra):
        self.authenticate(self.client_user)
        payload = {"description": "The tap is leaking again."}
        payload.update(extra)
        return self.client.post(
            reverse("booking-warranty-claims", args=[booking.id]),
            payload,
            format="json",
        )


class WarrantyBidAndQuoteTests(WarrantyTestBase):
    def test_bid_can_be_created_with_and_without_warranty(self):
        service_request = self.create_request()
        with_warranty = self.submit_bid(
            service_request, warranty_days=90, warranty_terms="One year on parts."
        )
        self.assertEqual(with_warranty.warranty_days, 90)
        self.assertEqual(with_warranty.warranty_terms, "One year on parts.")

        self.authenticate(self.provider_admin)
        response = self.client.patch(
            reverse("bid-detail", args=[with_warranty.id]),
            {"warranty_days": None, "warranty_terms": ""},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIsNone(response.data["warranty_days"])
        self.assertEqual(response.data["warranty_terms"], "")
        self.assertIn("warranty_expires_at", response.data)
        self.assertIn("has_active_warranty", response.data)
        self.assertFalse(response.data["has_active_warranty"])

    def test_bid_without_warranty_exposes_null_period(self):
        service_request = self.create_request()
        self.authenticate(self.provider_admin)
        response = self.client.post(
            reverse("service-request-bids", args=[service_request.id]),
            self.bid_payload(warranty_terms=""),
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIsNone(response.data["warranty_days"])
        self.assertIsNone(response.data["warranty_expires_at"])
        self.assertFalse(response.data["has_active_warranty"])
        self.assertEqual(response.data["warranty_terms"], "")

    def test_bid_revision_accepts_warranty_days(self):
        service_request = self.create_request()
        bid = self.submit_bid(service_request)
        self.authenticate(self.provider_admin)
        response = self.client.post(
            reverse("bid-revise", args=[bid.id]),
            {"warranty_days": 120, "warranty_terms": "120 day warranty."},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        revised = Bid.objects.get(pk=response.data["id"])
        self.assertEqual(revised.warranty_days, 120)
        self.assertEqual(revised.warranty_terms, "120 day warranty.")
        self.assertEqual(response.data["warranty_days"], 120)
        self.assertTrue(response.data["has_active_warranty"])

    def test_accepting_bid_copies_warranty_to_booking(self):
        _, bid, booking = self.create_accepted_booking(warranty_days=45)
        self.assertEqual(booking.warranty_days, 45)
        self.assertEqual(booking.warranty_terms, "Parts and labour covered.")
        self.assertIsNone(booking.warranty_expires_at)
        self.assertFalse(booking.has_active_warranty)

        # Later quote submissions do not mutate the booking's warranty snapshot.
        self.authenticate(self.provider_admin)
        quote_response = self.client.post(
            reverse("bid-quotes", args=[bid.id]),
            {
                "description": "Updated quote",
                "price": "300.00",
                "warranty_days": 10,
                "warranty_terms": "Changed",
            },
            format="json",
        )
        self.assertEqual(quote_response.status_code, status.HTTP_201_CREATED)
        booking.refresh_from_db()
        self.assertEqual(booking.warranty_days, 45)
        self.assertEqual(booking.warranty_terms, "Parts and labour covered.")

    def test_quote_can_be_created_with_and_without_warranty_and_copied_on_accept(self):
        service_request = self.create_request()
        bid = self.submit_bid(
            service_request,
            pricing_model=Bid.PricingModel.BUDGET,
            price=None,
            warranty_days=30,
        )
        self.authenticate(self.client_user)
        self.assertEqual(
            self.client.post(reverse("bid-accept", args=[bid.id])).status_code,
            status.HTTP_200_OK,
        )

        self.authenticate(self.provider_admin)
        quote_without = self.client.post(
            reverse("bid-quotes", args=[bid.id]),
            {"description": "No warranty quote", "price": "400.00"},
            format="json",
        )
        self.assertEqual(quote_without.status_code, status.HTTP_201_CREATED)
        self.assertIsNone(quote_without.data["warranty_days"])
        self.assertIn("warranty_expires_at", quote_without.data)
        self.assertFalse(quote_without.data["has_active_warranty"])

        quote_with = self.client.post(
            reverse("bid-quotes", args=[bid.id]),
            {
                "description": "Warranty quote",
                "price": "450.00",
                "warranty_days": 180,
                "warranty_terms": "Six months warranty.",
            },
            format="json",
        )
        self.assertEqual(quote_with.status_code, status.HTTP_201_CREATED)
        self.assertEqual(quote_with.data["warranty_days"], 180)
        self.assertTrue(quote_with.data["has_active_warranty"])

        self.authenticate(self.client_user)
        accepted = self.client.post(
            reverse("quote-accept", args=[quote_with.data["id"]])
        )
        self.assertEqual(accepted.status_code, status.HTTP_200_OK)
        self.assertEqual(accepted.data["status"], Quote.Status.ACCEPTED)
        booking = Booking.objects.get(
            bid=bid, kind=Booking.Kind.EXECUTION
        )
        self.assertEqual(booking.warranty_days, 180)
        self.assertEqual(booking.warranty_terms, "Six months warranty.")

    def test_booking_serializer_exposes_warranty_fields(self):
        _, _, booking = self.create_accepted_booking(warranty_days=30)
        self.authenticate(self.client_user)
        response = self.client.get(reverse("booking-detail", args=[booking.id]))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["warranty_days"], 30)
        self.assertIsNone(response.data["warranty_expires_at"])
        self.assertFalse(response.data["has_active_warranty"])


class WarrantyCompletionTests(WarrantyTestBase):
    def test_confirm_completion_starts_warranty_period(self):
        _, _, booking = self.create_accepted_booking(warranty_days=30)
        before = timezone.now()
        response = self.complete_booking(booking)
        expected = before + timedelta(days=30)

        self.assertEqual(response.data["status"], Booking.Status.COMPLETED)
        self.assertIsNotNone(booking.warranty_expires_at)
        self.assertAlmostEqual(
            booking.warranty_expires_at, expected, delta=timedelta(minutes=1)
        )
        self.assertTrue(response.data["has_active_warranty"])

    def test_confirm_completion_without_warranty_leaves_expiry_empty(self):
        _, _, booking = self.create_accepted_booking(warranty_days=None)
        self.complete_booking(booking)
        self.assertIsNone(booking.warranty_expires_at)
        self.assertFalse(booking.has_active_warranty)


class WarrantyOpenAPITests(WarrantyTestBase):
    def test_schema_documents_warranty_endpoints_and_fields(self):
        response = self.client.get(reverse("schema"), HTTP_ACCEPT="application/json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        schema = response.json()
        for path in (
            "/api/v1/bids/{id}/quotes",
            "/api/v1/bookings/{id}/warranty-claims",
            "/api/v1/warranty-claims/{id}",
            "/api/v1/warranty-claims/{id}/respond",
            "/api/v1/warranty-claims/{id}/resolve",
        ):
            self.assertIn(path, schema["paths"])
        bid_schema = schema["components"]["schemas"]["Bid"]
        for field in ("warranty_days", "warranty_expires_at", "has_active_warranty"):
            self.assertIn(field, bid_schema["properties"])


class WarrantyClaimTests(WarrantyTestBase):
    def test_client_files_claim_with_attachment_and_notifies_provider(self):
        _, _, booking = self.create_accepted_booking(warranty_days=60)
        self.complete_booking(booking)
        attachment = SimpleUploadedFile(
            "evidence.jpg", b"fake-image", content_type="image/jpeg"
        )
        self.authenticate(self.client_user)
        response = self.client.post(
            reverse("booking-warranty-claims", args=[booking.id]),
            {
                "description": "The tap is leaking again.",
                "attachments": [attachment],
            },
            format="multipart",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["status"], WarrantyClaim.Status.SUBMITTED)
        self.assertEqual(len(response.data["attachments"]), 1)
        claim = WarrantyClaim.objects.get(pk=response.data["id"])
        self.assertEqual(claim.attachments.count(), 1)
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.provider_admin,
                type=Notification.Type.WARRANTY_CLAIM_OPENED,
            ).exists()
        )

    def test_claim_flow_respond_resolve_notifies_both_parties(self):
        _, _, booking = self.create_accepted_booking(warranty_days=60)
        self.complete_booking(booking)
        claim_id = self.open_claim(booking).data["id"]

        self.authenticate(self.provider_admin)
        respond = self.client.post(
            reverse("warranty-claim-respond", args=[claim_id]),
            {"provider_response": "We will inspect it."},
            format="json",
        )
        self.assertEqual(respond.status_code, status.HTTP_200_OK)
        self.assertEqual(respond.data["status"], WarrantyClaim.Status.UNDER_REVIEW)
        self.assertEqual(respond.data["provider_response"], "We will inspect it.")
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.client_user,
                type=Notification.Type.WARRANTY_CLAIM_RESPONDED,
            ).exists()
        )

        resolve = self.client.post(
            reverse("warranty-claim-resolve", args=[claim_id]),
            {"resolution": "Technician dispatched.", "status": "resolved"},
            format="json",
        )
        self.assertEqual(resolve.status_code, status.HTTP_200_OK)
        self.assertEqual(resolve.data["status"], WarrantyClaim.Status.RESOLVED)
        self.assertEqual(resolve.data["resolution"], "Technician dispatched.")
        self.assertIsNotNone(resolve.data["resolved_at"])

    def test_claim_can_be_rejected(self):
        _, _, booking = self.create_accepted_booking(warranty_days=60)
        self.complete_booking(booking)
        claim_id = self.open_claim(booking).data["id"]
        self.authenticate(self.provider_admin)
        self.client.post(
            reverse("warranty-claim-respond", args=[claim_id]),
            {"provider_response": "Not covered."},
            format="json",
        )
        resolve = self.client.post(
            reverse("warranty-claim-resolve", args=[claim_id]),
            {"resolution": "Damage was pre-existing.", "status": "rejected"},
            format="json",
        )
        self.assertEqual(resolve.status_code, status.HTTP_200_OK)
        self.assertEqual(resolve.data["status"], WarrantyClaim.Status.REJECTED)

    def test_claim_rejected_when_no_warranty(self):
        _, _, booking = self.create_accepted_booking(warranty_days=None)
        self.complete_booking(booking)
        response = self.open_claim(booking)
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

    def test_claim_rejected_when_warranty_expired(self):
        _, _, booking = self.create_accepted_booking(warranty_days=30)
        self.complete_booking(booking)
        Booking.objects.filter(pk=booking.pk).update(
            warranty_expires_at=timezone.now() - timedelta(days=1)
        )
        response = self.open_claim(booking)
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

    def test_claim_rejected_when_booking_not_completed(self):
        _, _, booking = self.create_accepted_booking(warranty_days=30)
        Booking.objects.filter(pk=booking.pk).update(
            warranty_expires_at=timezone.now() + timedelta(days=30)
        )
        response = self.open_claim(booking)
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

    def test_claim_rejected_on_visit_booking(self):
        service_request = self.create_request()
        bid = self.submit_bid(
            service_request,
            pricing_model=Bid.PricingModel.BUDGET,
            price=None,
            warranty_days=30,
        )
        self.authenticate(self.client_user)
        self.client.post(reverse("bid-accept", args=[bid.id]))
        visit = Booking.objects.get(bid=bid, kind=Booking.Kind.VISIT)
        Booking.objects.filter(pk=visit.pk).update(
            status=Booking.Status.COMPLETED,
            warranty_expires_at=timezone.now() + timedelta(days=30),
        )
        response = self.open_claim(visit)
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

    def test_permissions_for_claim_endpoints(self):
        _, _, booking = self.create_accepted_booking(warranty_days=60)
        self.complete_booking(booking)

        self.authenticate(self.provider_admin)
        provider_create = self.client.post(
            reverse("booking-warranty-claims", args=[booking.id]),
            {"description": "Provider cannot open claims."},
            format="json",
        )
        self.assertEqual(provider_create.status_code, status.HTTP_403_FORBIDDEN)

        claim_id = self.open_claim(booking).data["id"]

        self.authenticate(self.other_client)
        self.assertEqual(
            self.client.get(
                reverse("warranty-claim-detail", args=[claim_id])
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.get(
                reverse("booking-warranty-claims", args=[booking.id])
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        self.authenticate(self.client_user)
        client_respond = self.client.post(
            reverse("warranty-claim-respond", args=[claim_id]),
            {"provider_response": "Client cannot respond."},
            format="json",
        )
        self.assertEqual(client_respond.status_code, status.HTTP_403_FORBIDDEN)

        # Both booking participants can list and retrieve claims.
        self.authenticate(self.provider_admin)
        self.assertEqual(
            self.client.get(
                reverse("booking-warranty-claims", args=[booking.id])
            ).status_code,
            status.HTTP_200_OK,
        )
        detail = self.client.get(reverse("warranty-claim-detail", args=[claim_id]))
        self.assertEqual(detail.status_code, status.HTTP_200_OK)
        self.assertIn("attachments", detail.data)
