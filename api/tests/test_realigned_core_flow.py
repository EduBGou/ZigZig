"""End-to-end tests for the realigned core flow (navigation, Visits, payments)."""

from datetime import timedelta
from decimal import Decimal

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import status

from ..models import (
    Bid,
    Booking,
    Notification,
    Payment,
    PublicService,
    ScheduleProposal,
    ServiceRequest,
    Visit,
)
from ..services.bookings import (
    confirmation_window,
    process_booking_deadlines,
)
from ..services.service_requests import close_if_expired
from .common import ServiceRequestTestBase


class RealignedFlowTestBase(ServiceRequestTestBase):
    def make_provider(self, suffix="two"):
        user = self.create_user(
            email=f"provider{suffix}@example.com",
            username=f"provider{suffix}",
            name=f"Provider {suffix}",
        )
        provider = self.create_provider(
            user, name=f"Provider {suffix}", description="Other services."
        )
        return user, provider

    def submit_bid_for(self, service_request, admin, provider, **overrides):
        self.authenticate(admin)
        payload = self.bid_payload(provider_id=provider.id, **overrides)
        response = self.client.post(
            reverse("service-request-bids", args=[service_request.id]),
            payload,
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        return Bid.objects.get(pk=response.data["id"])

    def visit_payload(self, provider, **overrides):
        payload = {
            "provider_id": provider.id,
            "price": "50.00",
            "conditions": "Visit conditions.",
            "warranty_terms": "Visit warranty.",
            "estimated_duration": "01:00:00",
            "estimated_service_value": "180.00",
            "service_value_note": "Parts quoted separately.",
            "message": "Can inspect first.",
        }
        payload.update(overrides)
        return payload

    def propose_visit_response(
        self, source, admin=None, provider=None, **overrides
    ):
        admin = admin or self.provider_admin
        provider = provider or self.provider
        self.authenticate(admin)
        return self.client.post(
            reverse("service-request-visits", args=[source.id]),
            self.visit_payload(provider, **overrides),
            format="json",
        )

    def propose_visit(self, source, admin=None, provider=None, **overrides):
        response = self.propose_visit_response(
            source, admin=admin, provider=provider, **overrides
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        return Visit.objects.get(pk=response.data["id"])

    def accept(self, bid, user=None):
        self.authenticate(user or self.client_user)
        response = self.client.post(reverse("bid-accept", args=[bid.id]))
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        bid.refresh_from_db()
        return response

    def pay(self, booking):
        self.authenticate(self.client_user)
        response = self.client.post(reverse("booking-pay", args=[booking.id]))
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        booking.refresh_from_db()
        return response

    def accepted_booking(self, pay=True, **bid_overrides):
        service_request = self.create_request()
        bid = self.submit_bid(service_request, **bid_overrides)
        self.accept(bid)
        booking = Booking.objects.get(bid=bid)
        if pay:
            self.pay(booking)
        return service_request, bid, booking

    def accepted_paid_visit(self, pay=True, schedule_in=None):
        source = self.create_request()
        visit = self.propose_visit(source)
        visit_bid = visit.bids.get()
        self.accept(visit_bid)
        booking = Booking.objects.get(bid=visit_bid)
        if pay:
            self.pay(booking)
        if schedule_in is not None:
            start = timezone.now() + schedule_in
            self.set_booking(
                booking,
                start_datetime=start,
                end_datetime=start + timedelta(hours=1),
                status=Booking.Status.SCHEDULED,
            )
        return source, visit, visit_bid, booking

    def set_booking(self, booking, **fields):
        Booking.objects.filter(pk=booking.pk).update(**fields)
        booking.refresh_from_db()
        return booking

    def schedule_booking(self, booking, start, duration=None, status_value=None):
        duration = duration or booking.bid.estimated_duration or timedelta(hours=1)
        return self.set_booking(
            booking,
            start_datetime=start,
            end_datetime=start + duration,
            status=status_value or Booking.Status.SCHEDULED,
        )

    def create_schedule_proposal(self, booking, start, as_provider=False, admin=None):
        admin = admin or self.provider_admin
        if as_provider:
            self.authenticate(admin)
        else:
            self.authenticate(self.client_user)
        response = self.client.post(
            reverse("booking-schedule-proposals", args=[booking.id]),
            {"proposed_start": start.isoformat()},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        return ScheduleProposal.objects.get(pk=response.data["id"])


class ModelRealignmentTests(RealignedFlowTestBase):
    def test_legacy_window_budget_and_quote_structures_are_removed(self):
        from .. import models

        for name in ("RequestTimeWindow", "Budget", "Quote", "QuoteItem"):
            self.assertFalse(hasattr(models, name), name)

        request_fields = {field.name for field in ServiceRequest._meta.get_fields()}
        self.assertNotIn("time_windows", request_fields)
        self.assertNotIn("flexible_schedule", request_fields)
        self.assertNotIn("quote", request_fields)

        bid_fields = {field.name for field in Bid._meta.get_fields()}
        for name in (
            "pricing_model",
            "visit_fee",
            "deductible_visit_fee",
            "proposed_start",
            "proposed_end",
        ):
            self.assertNotIn(name, bid_fields)

        booking_fields = {field.name for field in Booking._meta.get_fields()}
        self.assertNotIn("quote", booking_fields)
        self.assertNotIn("visit_fee", booking_fields)

        payment_fields = {field.name for field in Payment._meta.get_fields()}
        self.assertIn("refunded_amount", payment_fields)
        self.assertIn("provider_payout_amount", payment_fields)

    def test_proxy_models_are_distinguished_by_kind_and_force_it_on_save(self):
        public_service = self.create_request()
        visit = self.propose_visit(public_service)

        self.assertTrue(PublicService.objects.filter(pk=public_service.pk).exists())
        self.assertFalse(Visit.objects.filter(pk=public_service.pk).exists())
        self.assertTrue(Visit.objects.filter(pk=visit.pk).exists())
        self.assertFalse(PublicService.objects.filter(pk=visit.pk).exists())

        visit.kind = ServiceRequest.Kind.PUBLIC_SERVICE
        visit.save(update_fields=["kind"])
        visit.refresh_from_db()
        self.assertEqual(visit.kind, ServiceRequest.Kind.VISIT)

    def test_visit_is_private_and_never_enters_marketplace_or_matching(self):
        public_service = self.create_request()
        visit = self.propose_visit(public_service)

        self.authenticate(self.client_user)
        listed = self.client.get(reverse("service-requests"))
        listed_ids = {item["id"] for item in listed.data}
        self.assertIn(public_service.id, listed_ids)
        self.assertNotIn(visit.id, listed_ids)

        self.authenticate(self.provider_admin)
        marketplace = self.client.get(reverse("marketplace-requests"))
        marketplace_ids = {item["id"] for item in marketplace.data["results"]}
        self.assertEqual(marketplace_ids, {public_service.id})

        other_admin, other_provider = self.make_provider()
        self.authenticate(other_admin)
        detail = self.client.get(reverse("visit-detail", args=[visit.id]))
        self.assertEqual(detail.status_code, status.HTTP_403_FORBIDDEN)
        other_visits = self.client.get(
            reverse("service-request-visits", args=[public_service.id])
        )
        self.assertEqual(other_visits.data, [])


class VisitProposalTests(RealignedFlowTestBase):
    def test_propose_visit_atomically_creates_visit_bid_history_and_note(self):
        public_service = self.create_request()

        response = self.propose_visit_response(public_service)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        visit = Visit.objects.get(pk=response.data["id"])
        bid = visit.bids.get()

        self.assertEqual(visit.kind, ServiceRequest.Kind.VISIT)
        self.assertEqual(visit.client, self.client_user)
        self.assertEqual(visit.provider, self.provider)
        self.assertEqual(visit.origin_request, public_service)
        self.assertEqual(visit.status, ServiceRequest.Status.OPEN)
        self.assertEqual(visit.estimated_service_value, Decimal("180.00"))
        self.assertEqual(visit.service_value_note, "Parts quoted separately.")
        self.assertEqual(visit.status_history.count(), 1)
        self.assertEqual(
            visit.status_history.get().new_status, ServiceRequest.Status.OPEN
        )

        self.assertEqual(bid.provider, self.provider)
        self.assertEqual(bid.side, Bid.Side.PROVIDER)
        self.assertEqual(bid.author, self.provider_admin)
        self.assertEqual(bid.version, 1)
        self.assertEqual(bid.price, Decimal("50.00"))
        self.assertEqual(bid.estimated_duration, timedelta(hours=1))
        self.assertEqual(bid.status, Bid.Status.SUBMITTED)

        public_service.refresh_from_db()
        self.assertEqual(public_service.status, ServiceRequest.Status.OPEN)
        self.assertEqual(public_service.bids.count(), 0)
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.client_user,
                type=Notification.Type.VISIT_PROPOSED,
                dedup_key=f"visit_proposed:{visit.id}",
            ).exists()
        )
        self.assertEqual(response.data["estimated_service_value_note"], "Parts quoted separately.")
        self.assertEqual(response.data["origin_request_id"], public_service.id)
        self.assertEqual(response.data["visit_bid"]["id"], bid.id)

    def test_invalid_visit_proposal_does_not_leave_partial_records(self):
        public_service = self.create_request()
        response = self.propose_visit_response(
            public_service, price="-5", estimated_service_value="abc"
        )
        self.assertIn(response.status_code, (400,))
        self.assertEqual(Visit.objects.count(), 0)
        self.assertEqual(Bid.objects.count(), 0)
        self.assertEqual(public_service.bids.count(), 0)

        missing_price = self.propose_visit_response(
            public_service, price=None, informed_value=None
        )
        self.assertEqual(missing_price.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Visit.objects.count(), 0)

    def test_provider_must_withdraw_active_service_bid_before_proposing_visit(self):
        public_service = self.create_request()
        service_bid = self.submit_bid(public_service)

        blocked = self.propose_visit_response(public_service)
        self.assertEqual(blocked.status_code, status.HTTP_409_CONFLICT)
        self.assertIn("withdraw", blocked.data["detail"])
        self.assertEqual(Visit.objects.count(), 0)

        self.authenticate(self.provider_admin)
        withdrawn = self.client.post(
            reverse("bid-withdraw", args=[service_bid.id])
        )
        self.assertEqual(withdrawn.status_code, status.HTTP_200_OK)

        visit = self.propose_visit(public_service)
        self.assertEqual(visit.kind, ServiceRequest.Kind.VISIT)

    def test_pending_visit_blocks_provider_service_bid_until_visit_terminal(self):
        public_service = self.create_request()
        visit = self.propose_visit(public_service)
        visit_bid = visit.bids.get()

        self.authenticate(self.provider_admin)
        response = self.client.post(
            reverse("service-request-bids", args=[public_service.id]),
            self.bid_payload(),
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertIn("pending Visit", response.data["detail"])
        self.assertEqual(public_service.bids.count(), 0)

        self.authenticate(self.client_user)
        rejected = self.client.post(reverse("bid-reject", args=[visit_bid.id]))
        self.assertEqual(rejected.status_code, status.HTTP_200_OK)
        visit.refresh_from_db()
        self.assertEqual(visit.status, ServiceRequest.Status.CANCELLED)

        reopened_bid = self.submit_bid(public_service)
        self.assertEqual(reopened_bid.status, Bid.Status.SUBMITTED)

    def test_awarded_unfinished_visit_also_blocks_service_bid_for_source(self):
        public_service = self.create_request()
        visit = self.propose_visit(public_service)
        self.accept(visit.bids.get())

        self.authenticate(self.provider_admin)
        response = self.client.post(
            reverse("service-request-bids", args=[public_service.id]),
            self.bid_payload(),
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        public_service.refresh_from_db()
        self.assertEqual(public_service.status, ServiceRequest.Status.OPEN)

    def test_duplicate_pending_visit_for_same_provider_is_rejected(self):
        public_service = self.create_request()
        self.propose_visit(public_service)
        duplicate = self.propose_visit_response(public_service)
        self.assertEqual(duplicate.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(Visit.objects.count(), 1)

    def test_visit_cannot_originate_another_visit(self):
        public_service = self.create_request()
        visit = self.propose_visit(public_service)
        other_admin, other_provider = self.make_provider()

        self.authenticate(other_admin)
        via_visits = self.client.post(
            reverse("visits"),
            {"origin_request": visit.id, **self.visit_payload(other_provider)},
            format="json",
        )
        self.assertEqual(via_visits.status_code, status.HTTP_409_CONFLICT)

        via_nested = self.propose_visit_response(
            visit, admin=other_admin, provider=other_provider
        )
        self.assertEqual(via_nested.status_code, status.HTTP_409_CONFLICT)

        listed = self.client.get(reverse("service-request-visits", args=[visit.id]))
        self.assertEqual(listed.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(Visit.objects.filter(origin_request=visit).count(), 0)


class VisitAcceptanceTests(RealignedFlowTestBase):
    def test_accepting_visit_reveals_address_and_keeps_public_service_and_bids(self):
        public_service = self.create_request()
        other_admin, other_provider = self.make_provider()
        other_bid = self.submit_bid_for(
            public_service, other_admin, other_provider
        )

        visit = self.propose_visit(public_service)
        visit_bid = visit.bids.get()

        self.authenticate(self.provider_admin)
        before = self.client.get(reverse("visit-detail", args=[visit.id]))
        self.assertEqual(before.status_code, status.HTTP_200_OK)
        self.assertNotIn("address_line", before.data)
        self.assertNotIn("postal_code", before.data)

        self.accept(visit_bid)

        visit.refresh_from_db()
        visit_bid.refresh_from_db()
        public_service.refresh_from_db()
        other_bid.refresh_from_db()
        booking = Booking.objects.get(bid=visit_bid)
        payment = booking.payments.get()

        self.assertEqual(visit.status, ServiceRequest.Status.AWARDED)
        self.assertEqual(visit_bid.status, Bid.Status.ACCEPTED)
        self.assertEqual(public_service.status, ServiceRequest.Status.OPEN)
        self.assertEqual(other_bid.status, Bid.Status.SUBMITTED)
        self.assertEqual(booking.kind, Booking.Kind.VISIT)
        self.assertEqual(booking.status, Booking.Status.AWAITING_PAYMENT)
        self.assertEqual(payment.status, Payment.Status.PENDING)
        self.assertEqual(payment.amount, Decimal("50.00"))

        self.authenticate(self.provider_admin)
        after = self.client.get(reverse("visit-detail", args=[visit.id]))
        self.assertEqual(after.data["address_line"], public_service.address_line)
        self.assertEqual(after.data["postal_code"], public_service.postal_code)
        bid_detail = self.client.get(reverse("bid-detail", args=[visit_bid.id]))
        self.assertEqual(bid_detail.data["address_line"], public_service.address_line)

        self.authenticate(self.client_user)
        source_detail = self.client.get(
            reverse("service-request-detail", args=[public_service.id])
        )
        self.assertEqual(source_detail.status_code, status.HTTP_200_OK)
        self.assertEqual(source_detail.data["status"], ServiceRequest.Status.OPEN)

    def test_accepting_service_bid_cancels_pending_visits_and_rejects_visit_bids(self):
        public_service = self.create_request()
        visit = self.propose_visit(public_service)
        visit_bid = visit.bids.get()
        other_admin, other_provider = self.make_provider()
        winning = self.submit_bid_for(public_service, other_admin, other_provider)

        self.accept(winning)

        visit.refresh_from_db()
        visit_bid.refresh_from_db()
        public_service.refresh_from_db()
        self.assertEqual(public_service.status, ServiceRequest.Status.AWARDED)
        self.assertEqual(visit.status, ServiceRequest.Status.CANCELLED)
        self.assertEqual(visit_bid.status, Bid.Status.REJECTED)
        booking = Booking.objects.get(bid=winning)
        self.assertEqual(booking.kind, Booking.Kind.EXECUTION)
        self.assertEqual(booking.status, Booking.Status.AWAITING_PAYMENT)
        self.assertEqual(booking.payments.get().amount, Decimal("220.00"))

    def test_already_rejected_service_bids_remain_rejected_on_award(self):
        public_service = self.create_request()
        other_admin, other_provider = self.make_provider()
        third_admin, third_provider = self.make_provider("three")
        rejected_bid = self.submit_bid_for(public_service, other_admin, other_provider)
        winning = self.submit_bid_for(public_service, third_admin, third_provider)
        self.authenticate(self.client_user)
        reject = self.client.post(reverse("bid-reject", args=[rejected_bid.id]))
        self.assertEqual(reject.status_code, status.HTTP_200_OK)

        self.accept(winning)

        rejected_bid.refresh_from_db()
        self.assertEqual(rejected_bid.status, Bid.Status.REJECTED)

    def test_competing_service_bids_rejected_and_charges_are_separate(self):
        public_service = self.create_request()
        first = self.submit_bid(public_service)
        other_admin, other_provider = self.make_provider()
        second = self.submit_bid_for(public_service, other_admin, other_provider)

        self.accept(first)

        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.status, Bid.Status.ACCEPTED)
        self.assertEqual(second.status, Bid.Status.REJECTED)
        service_booking = Booking.objects.get(bid=first)
        self.assertEqual(service_booking.kind, Booking.Kind.EXECUTION)
        self.assertEqual(service_booking.payments.get().amount, Decimal("220.00"))

    def test_paid_visit_refunded_late_when_service_bid_is_accepted(self):
        public_service = self.create_request()
        visit = self.propose_visit(public_service)
        visit_bid = visit.bids.get()
        self.accept(visit_bid)
        visit_booking = Booking.objects.get(bid=visit_bid)
        self.pay(visit_booking)
        self.schedule_booking(
            visit_booking, timezone.now() + timedelta(hours=10)
        )
        other_admin, other_provider = self.make_provider()
        service_bid = self.submit_bid_for(
            public_service, other_admin, other_provider
        )

        self.accept(service_bid)

        visit.refresh_from_db()
        visit_bid.refresh_from_db()
        visit_booking.refresh_from_db()
        payment = visit_booking.payments.get()
        self.assertEqual(visit.status, ServiceRequest.Status.CANCELLED)
        self.assertEqual(visit_bid.status, Bid.Status.CANCELLED)
        self.assertEqual(visit_booking.status, Booking.Status.CANCELLED)
        self.assertEqual(payment.status, Payment.Status.PARTIALLY_REFUNDED)
        self.assertEqual(payment.refunded_amount, Decimal("45.00"))
        self.assertEqual(payment.provider_payout_amount, Decimal("5.00"))
        self.assertEqual(
            Payment.objects.get(booking=Booking.objects.get(bid=service_bid)).amount,
            Decimal("220.00"),
        )

    def test_paid_visit_refunded_in_full_outside_late_window(self):
        public_service = self.create_request()
        visit = self.propose_visit(public_service)
        visit_bid = visit.bids.get()
        self.accept(visit_bid)
        visit_booking = Booking.objects.get(bid=visit_bid)
        self.pay(visit_booking)
        self.schedule_booking(
            visit_booking, timezone.now() + timedelta(hours=48)
        )
        other_admin, other_provider = self.make_provider()
        service_bid = self.submit_bid_for(
            public_service, other_admin, other_provider
        )

        self.accept(service_bid)

        visit_booking.refresh_from_db()
        payment = visit_booking.payments.get()
        self.assertEqual(payment.status, Payment.Status.REFUNDED)
        self.assertEqual(payment.refunded_amount, Decimal("50.00"))
        self.assertEqual(payment.provider_payout_amount, Decimal("0.00"))
        self.assertEqual(visit_booking.status, Booking.Status.CANCELLED)

    def test_paid_visit_with_open_confirmation_window_follows_normal_flow(self):
        public_service = self.create_request()
        visit = self.propose_visit(public_service)
        visit_bid = visit.bids.get()
        self.accept(visit_bid)
        visit_booking = Booking.objects.get(bid=visit_bid)
        self.pay(visit_booking)
        self.schedule_booking(
            visit_booking, timezone.now() - timedelta(hours=1)
        )
        other_admin, other_provider = self.make_provider()
        service_bid = self.submit_bid_for(
            public_service, other_admin, other_provider
        )

        self.accept(service_bid)

        visit.refresh_from_db()
        visit_booking.refresh_from_db()
        self.assertEqual(visit.status, ServiceRequest.Status.AWARDED)
        self.assertEqual(
            visit_booking.status, Booking.Status.AWAITING_CONFIRMATION
        )
        self.assertEqual(visit_booking.payments.get().status, Payment.Status.HELD)

        # The Visit can still be confirmed normally, paying its Provider.
        self.authenticate(self.client_user)
        confirmed = self.client.post(
            reverse("booking-confirm-completion", args=[visit_booking.id])
        )
        self.assertEqual(confirmed.status_code, status.HTTP_200_OK)
        visit.refresh_from_db()
        self.assertEqual(visit.status, ServiceRequest.Status.COMPLETED)
        self.assertEqual(
            visit_booking.payments.get().status, Payment.Status.RELEASED
        )

    def test_public_service_cancel_and_expiry_cascade_unfinished_visits(self):
        public_service = self.create_request()
        open_visit = self.propose_visit(public_service)
        open_bid = open_visit.bids.get()
        self.authenticate(self.client_user)
        cancelled = self.client.post(
            reverse("service-request-cancel", args=[public_service.id])
        )
        self.assertEqual(cancelled.status_code, status.HTTP_200_OK)
        open_visit.refresh_from_db()
        open_bid.refresh_from_db()
        self.assertEqual(open_visit.status, ServiceRequest.Status.CANCELLED)
        self.assertEqual(open_bid.status, Bid.Status.REJECTED)

        public_service_two = self.create_request(title="Expiring source")
        visit_two = self.propose_visit(public_service_two)
        visit_two_bid = visit_two.bids.get()
        self.accept(visit_two_bid)
        booking_two = Booking.objects.get(bid=visit_two_bid)
        self.pay(booking_two)
        self.schedule_booking(booking_two, timezone.now() + timedelta(hours=10))
        ServiceRequest.objects.filter(pk=public_service_two.id).update(
            expires_at=timezone.now() - timedelta(hours=1)
        )
        public_service_two.refresh_from_db()
        close_if_expired(public_service_two)
        booking_two.refresh_from_db()
        visit_two.refresh_from_db()
        self.assertEqual(public_service_two.status, ServiceRequest.Status.EXPIRED)
        self.assertEqual(visit_two.status, ServiceRequest.Status.CANCELLED)
        self.assertEqual(
            booking_two.payments.get().status, Payment.Status.PARTIALLY_REFUNDED
        )


class VenueNegotiationTests(RealignedFlowTestBase):
    def test_two_sided_counterproposal_versions_and_authorization(self):
        service_request = self.create_request()
        original = self.submit_bid(service_request)

        self.authenticate(self.client_user)
        client_counter = self.client.post(
            reverse("bid-counter", args=[original.id]),
            {
                "price": "180.00",
                "conditions": "Client terms.",
                "warranty_days": 30,
                "warranty_terms": "30 days.",
                "estimated_duration": "02:30:00",
                "message": "Can you do this?",
            },
            format="json",
        )
        self.assertEqual(client_counter.status_code, status.HTTP_201_CREATED)
        version_two = Bid.objects.get(pk=client_counter.data["id"])
        original.refresh_from_db()
        self.assertEqual(original.status, Bid.Status.SUPERSEDED)
        self.assertEqual(version_two.version, 2)
        self.assertEqual(version_two.side, Bid.Side.CLIENT)
        self.assertEqual(version_two.author, self.client_user)
        self.assertEqual(version_two.price, Decimal("180.00"))
        self.assertEqual(version_two.estimated_duration, timedelta(hours=2, minutes=30))
        self.assertFalse(version_two.requires_review)
        self.assertEqual(original.price, Decimal("220.00"))
        self.assertEqual(original.author, self.provider_admin)

        # Same side cannot counter its own latest version.
        same_side = self.client.post(
            reverse("bid-revise", args=[version_two.id]),
            {"price": "170.00"},
            format="json",
        )
        self.assertEqual(same_side.status_code, status.HTTP_409_CONFLICT)

        # Provider may respond with a counterproposal.
        self.authenticate(self.provider_admin)
        provider_counter = self.client.post(
            reverse("bid-counter", args=[version_two.id]),
            {"price": "195.00", "estimated_duration": "02:00:00"},
            format="json",
        )
        self.assertEqual(provider_counter.status_code, status.HTTP_201_CREATED)
        version_three = Bid.objects.get(pk=provider_counter.data["id"])
        version_two.refresh_from_db()
        self.assertEqual(version_two.status, Bid.Status.SUPERSEDED)
        self.assertEqual(version_three.version, 3)
        self.assertEqual(version_three.side, Bid.Side.PROVIDER)
        self.assertEqual(version_three.author, self.provider_admin)
        self.assertEqual(version_three.price, Decimal("195.00"))

        # Only the opposite side may accept/reject the latest version.
        own_accept = self.client.post(reverse("bid-accept", args=[version_three.id]))
        self.assertEqual(own_accept.status_code, status.HTTP_409_CONFLICT)
        own_reject = self.client.post(reverse("bid-reject", args=[version_three.id]))
        self.assertEqual(own_reject.status_code, status.HTTP_409_CONFLICT)

        self.authenticate(self.client_user)
        superseded_accept = self.client.post(
            reverse("bid-accept", args=[original.id])
        )
        self.assertEqual(superseded_accept.status_code, status.HTTP_409_CONFLICT)
        rejected = self.client.post(reverse("bid-reject", args=[version_three.id]))
        self.assertEqual(rejected.status_code, status.HTTP_200_OK)
        version_three.refresh_from_db()
        self.assertEqual(version_three.status, Bid.Status.REJECTED)
        self.assertTrue(
            Bid.objects.get(pk=original.id).status == Bid.Status.SUPERSEDED
        )
        self.assertTrue(
            Bid.objects.get(pk=version_two.id).status == Bid.Status.SUPERSEDED
        )

    def test_accepting_client_counterproposal_awards_request(self):
        service_request = self.create_request()
        original = self.submit_bid(service_request)
        self.authenticate(self.client_user)
        counter = self.client.post(
            reverse("bid-counter", args=[original.id]),
            {"price": "175.00", "estimated_duration": "01:30:00"},
            format="json",
        )
        self.assertEqual(counter.status_code, status.HTTP_201_CREATED)
        counter_bid = Bid.objects.get(pk=counter.data["id"])
        self.assertEqual(counter_bid.side, Bid.Side.CLIENT)

        self.authenticate(self.provider_admin)
        accepted = self.client.post(reverse("bid-accept", args=[counter_bid.id]))
        self.assertEqual(accepted.status_code, status.HTTP_200_OK, accepted.data)
        counter_bid.refresh_from_db()
        service_request.refresh_from_db()
        booking = Booking.objects.get(bid=counter_bid)
        self.assertEqual(counter_bid.status, Bid.Status.ACCEPTED)
        self.assertEqual(service_request.status, ServiceRequest.Status.AWARDED)
        self.assertEqual(booking.status, Booking.Status.AWAITING_PAYMENT)
        self.assertEqual(booking.payments.get().amount, Decimal("175.00"))
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.client_user,
                type=Notification.Type.BID_ACCEPTED,
                dedup_key=f"bid_accepted:{counter_bid.id}",
            ).exists()
        )

    def test_visit_bid_can_also_be_negotiated_two_sided(self):
        service_request = self.create_request()
        visit = self.propose_visit(service_request)
        visit_bid = visit.bids.get()
        self.authenticate(self.client_user)
        counter = self.client.post(
            reverse("bid-counter", args=[visit_bid.id]),
            {"price": "65.00", "warranty_days": 15, "estimated_duration": "00:45:00"},
            format="json",
        )
        self.assertEqual(counter.status_code, status.HTTP_201_CREATED)
        new_bid = Bid.objects.get(pk=counter.data["id"])
        self.assertEqual(new_bid.side, Bid.Side.CLIENT)
        self.assertEqual(new_bid.version, 2)
        visit_bid.refresh_from_db()
        self.assertEqual(visit_bid.status, Bid.Status.SUPERSEDED)

        self.authenticate(self.provider_admin)
        accepted = self.client.post(reverse("bid-accept", args=[new_bid.id]))
        self.assertEqual(accepted.status_code, status.HTTP_200_OK)
        visit.refresh_from_db()
        new_bid.refresh_from_db()
        self.assertEqual(visit.status, ServiceRequest.Status.AWARDED)
        self.assertEqual(new_bid.status, Bid.Status.ACCEPTED)
        booking = Booking.objects.get(bid=new_bid)
        self.assertEqual(booking.kind, Booking.Kind.VISIT)
        self.assertEqual(booking.payments.get().amount, Decimal("65.00"))
        self.assertEqual(booking.warranty_days, 15)


class PaymentAndSchedulingTests(RealignedFlowTestBase):
    def test_client_pays_and_payment_is_held(self):
        service_request, bid, booking = self.accepted_booking(pay=False)
        self.authenticate(self.provider_admin)
        forbidden = self.client.post(reverse("booking-pay", args=[booking.id]))
        self.assertEqual(forbidden.status_code, status.HTTP_403_FORBIDDEN)

        self.pay(booking)
        payment = booking.payments.get()
        self.assertEqual(booking.status, Booking.Status.AWAITING_SCHEDULE)
        self.assertEqual(payment.status, Payment.Status.HELD)
        self.assertEqual(payment.amount, Decimal("220.00"))
        self.assertTrue(payment.payment_provider_reference.startswith("SIM-"))
        self.assertIsNotNone(payment.paid_at)
        self.assertEqual(payment.provider_payout_amount, Decimal("0.00"))

        self.authenticate(self.client_user)
        again = self.client.post(reverse("booking-pay", args=[booking.id]))
        self.assertEqual(again.status_code, status.HTTP_409_CONFLICT)

        self.authenticate(self.provider_admin)
        listing = self.client.get(reverse("booking-payments", args=[booking.id]))
        self.assertEqual(listing.status_code, status.HTTP_200_OK)
        self.assertEqual(len(listing.data), 1)
        detail = self.client.get(reverse("payment-detail", args=[payment.id]))
        self.assertEqual(detail.status_code, status.HTTP_200_OK)
        self.assertEqual(detail.data["status"], Payment.Status.HELD)

        other_admin, _ = self.make_provider()
        self.authenticate(other_admin)
        denied = self.client.get(reverse("payment-detail", args=[payment.id]))
        self.assertEqual(denied.status_code, status.HTTP_403_FORBIDDEN)

    def test_unpaid_booking_times_out_and_public_service_reopens(self):
        service_request, bid, booking = self.accepted_booking(pay=False)
        Booking.objects.filter(pk=booking.pk).update(
            created_at=timezone.now() - timedelta(hours=25)
        )
        process_booking_deadlines()

        booking.refresh_from_db()
        receipt = booking.payments.get()
        bid.refresh_from_db()
        service_request.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CANCELLED)
        self.assertEqual(booking.cancelled_by, Booking.Party.SYSTEM)
        self.assertEqual(receipt.status, Payment.Status.CANCELLED)
        self.assertEqual(receipt.refunded_amount, Decimal("0.00"))
        self.assertEqual(bid.status, Bid.Status.CANCELLED)
        self.assertEqual(service_request.status, ServiceRequest.Status.OPEN)

        self.authenticate(self.client_user)
        late_pay = self.client.post(reverse("booking-pay", args=[booking.id]))
        self.assertEqual(late_pay.status_code, status.HTTP_409_CONFLICT)

    def test_payment_timeout_is_configurable(self):
        _, _, first = self.accepted_booking(pay=False)
        _, _, second = self.accepted_booking(pay=False)
        Booking.objects.filter(pk=first.pk).update(
            created_at=timezone.now() - timedelta(minutes=90)
        )
        Booking.objects.filter(pk=second.pk).update(
            created_at=timezone.now() - timedelta(minutes=30)
        )
        with override_settings(BOOKING_PAYMENT_TIMEOUT_HOURS=1):
            process_booking_deadlines()
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.status, Booking.Status.CANCELLED)
        self.assertEqual(second.status, Booking.Status.AWAITING_PAYMENT)

    def test_schedule_requires_payment_and_acceptance_updates_booking(self):
        service_request, bid, booking = self.accepted_booking(
            pay=False, estimated_duration="02:00:00"
        )
        proposed_start = timezone.now() + timedelta(days=2)
        self.authenticate(self.client_user)
        unpaid = self.client.post(
            reverse("booking-schedule-proposals", args=[booking.id]),
            {"proposed_start": proposed_start.isoformat()},
            format="json",
        )
        self.assertEqual(unpaid.status_code, status.HTTP_409_CONFLICT)

        self.pay(booking)
        proposal = self.create_schedule_proposal(booking, proposed_start)
        booking.refresh_from_db()
        self.assertIsNone(booking.start_datetime)
        self.assertEqual(booking.status, Booking.Status.AWAITING_SCHEDULE)
        self.assertEqual(
            proposal.proposed_end, proposed_start + timedelta(hours=2)
        )

        # Proposer cannot answer their own proposal.
        self.authenticate(self.client_user)
        own = self.client.post(
            reverse("schedule-proposal-accept", args=[proposal.id])
        )
        self.assertEqual(own.status_code, status.HTTP_409_CONFLICT)

        self.authenticate(self.provider_admin)
        accepted = self.client.post(
            reverse("schedule-proposal-accept", args=[proposal.id])
        )
        self.assertEqual(accepted.status_code, status.HTTP_200_OK, accepted.data)
        booking.refresh_from_db()
        proposal.refresh_from_db()
        self.assertEqual(proposal.status, ScheduleProposal.Status.ACCEPTED)
        self.assertEqual(booking.status, Booking.Status.SCHEDULED)
        self.assertEqual(booking.start_datetime, proposed_start)
        self.assertEqual(
            booking.end_datetime, proposed_start + timedelta(hours=2)
        )
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.client_user,
                type=Notification.Type.SCHEDULE_ACCEPTED,
                dedup_key=f"schedule_accepted:{proposal.id}",
            ).exists()
        )

    def test_schedule_proposal_validation_reject_and_superseding(self):
        _, _, booking = self.accepted_booking(estimated_duration="01:00:00")
        now = timezone.now()
        self.authenticate(self.client_user)
        invalid = self.client.post(
            reverse("booking-schedule-proposals", args=[booking.id]),
            {"proposed_start": (now - timedelta(hours=1)).isoformat()},
            format="json",
        )
        self.assertEqual(invalid.status_code, status.HTTP_400_BAD_REQUEST)

        first_start = now + timedelta(days=3)
        first = self.create_schedule_proposal(booking, first_start)
        second_start = now + timedelta(days=2)
        second = self.create_schedule_proposal(booking, second_start)
        first.refresh_from_db()
        self.assertEqual(first.status, ScheduleProposal.Status.SUPERSEDED)

        self.authenticate(self.provider_admin)
        rejected = self.client.post(
            reverse("schedule-proposal-reject", args=[second.id])
        )
        self.assertEqual(rejected.status_code, status.HTTP_200_OK)
        second.refresh_from_db()
        booking.refresh_from_db()
        self.assertEqual(second.status, ScheduleProposal.Status.REJECTED)
        self.assertIsNone(booking.start_datetime)
        self.assertEqual(booking.status, Booking.Status.AWAITING_SCHEDULE)

        # Create a real schedule, then check the before-current-start rule.
        accepted_proposal = self.create_schedule_proposal(booking, first_start)
        self.authenticate(self.provider_admin)
        accept = self.client.post(
            reverse("schedule-proposal-accept", args=[accepted_proposal.id])
        )
        self.assertEqual(accept.status_code, status.HTTP_200_OK)
        self.authenticate(self.client_user)
        too_late = self.client.post(
            reverse("booking-schedule-proposals", args=[booking.id]),
            {"proposed_start": (first_start + timedelta(days=1)).isoformat()},
            format="json",
        )
        self.assertEqual(too_late.status_code, status.HTTP_400_BAD_REQUEST)

    def test_either_side_can_propose_schedule_change_until_start(self):
        _, _, booking = self.accepted_booking(estimated_duration="01:00:00")
        now = timezone.now()
        current = now + timedelta(days=3)
        initial = self.create_schedule_proposal(booking, current)
        self.authenticate(self.provider_admin)
        accept = self.client.post(
            reverse("schedule-proposal-accept", args=[initial.id])
        )
        self.assertEqual(accept.status_code, status.HTTP_200_OK)

        earlier = now + timedelta(days=2)
        provider_proposal = self.create_schedule_proposal(
            booking, earlier, as_provider=True
        )
        booking.refresh_from_db()
        self.assertEqual(booking.start_datetime, current)
        self.authenticate(self.client_user)
        accepted = self.client.post(
            reverse("schedule-proposal-accept", args=[provider_proposal.id])
        )
        self.assertEqual(accepted.status_code, status.HTTP_200_OK)
        booking.refresh_from_db()
        self.assertEqual(booking.start_datetime, earlier)
        self.assertEqual(booking.end_datetime, earlier + timedelta(hours=1))

        even_earlier = now + timedelta(days=1)
        client_proposal = self.create_schedule_proposal(booking, even_earlier)
        self.authenticate(self.provider_admin)
        accepted = self.client.post(
            reverse("schedule-proposal-accept", args=[client_proposal.id])
        )
        self.assertEqual(accepted.status_code, status.HTTP_200_OK)
        booking.refresh_from_db()
        self.assertEqual(booking.start_datetime, even_earlier)

        self.schedule_booking(booking, now - timedelta(minutes=5))
        self.authenticate(self.client_user)
        after_start = self.client.post(
            reverse("booking-schedule-proposals", args=[booking.id]),
            {"proposed_start": (now + timedelta(hours=1)).isoformat()},
            format="json",
        )
        self.assertEqual(after_start.status_code, status.HTTP_409_CONFLICT)

    def test_pending_proposals_expire_when_proposed_time_arrives(self):
        _, _, booking = self.accepted_booking(estimated_duration="01:00:00")
        start = timezone.now() + timedelta(hours=2)
        proposal = self.create_schedule_proposal(booking, start)
        ScheduleProposal.objects.filter(pk=proposal.pk).update(
            proposed_start=timezone.now() - timedelta(minutes=1)
        )
        process_booking_deadlines()
        proposal.refresh_from_db()
        self.assertEqual(proposal.status, ScheduleProposal.Status.EXPIRED)

        self.authenticate(self.provider_admin)
        denied = self.client.post(
            reverse("schedule-proposal-accept", args=[proposal.id])
        )
        self.assertEqual(denied.status_code, status.HTTP_409_CONFLICT)
        proposal.refresh_from_db()
        self.assertEqual(proposal.status, ScheduleProposal.Status.EXPIRED)

        second = self.create_schedule_proposal(booking, timezone.now() + timedelta(days=1))
        ScheduleProposal.objects.filter(pk=second.pk).update(
            proposed_start=timezone.now() - timedelta(minutes=1)
        )
        self.authenticate(self.client_user)
        detail = self.client.get(reverse("schedule-proposal-detail", args=[second.id]))
        self.assertEqual(detail.status_code, status.HTTP_200_OK)
        self.assertEqual(detail.data["status"], ScheduleProposal.Status.EXPIRED)


class CancellationTests(RealignedFlowTestBase):
    def test_client_advance_cancellation_refunds_in_full(self):
        service_request, bid, booking = self.accepted_booking(
            estimated_duration="01:00:00"
        )
        self.schedule_booking(booking, timezone.now() + timedelta(hours=48))
        self.authenticate(self.client_user)
        response = self.client.post(reverse("booking-cancel", args=[booking.id]))
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        booking.refresh_from_db()
        payment = booking.payments.get()
        service_request.refresh_from_db()
        bid.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CANCELLED)
        self.assertEqual(booking.cancelled_by, Booking.Party.CLIENT)
        self.assertIsNotNone(booking.cancelled_at)
        self.assertEqual(payment.status, Payment.Status.REFUNDED)
        self.assertEqual(payment.refunded_amount, Decimal("220.00"))
        self.assertEqual(payment.provider_payout_amount, Decimal("0.00"))
        self.assertEqual(service_request.status, ServiceRequest.Status.CANCELLED)
        self.assertEqual(bid.status, Bid.Status.CANCELLED)

    def test_client_late_cancellation_retains_ten_percent_for_provider(self):
        _, _, booking = self.accepted_booking(estimated_duration="01:00:00")
        self.schedule_booking(booking, timezone.now() + timedelta(hours=10))
        self.authenticate(self.client_user)
        response = self.client.post(reverse("booking-cancel", args=[booking.id]))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        payment = booking.payments.get()
        self.assertEqual(payment.status, Payment.Status.PARTIALLY_REFUNDED)
        self.assertEqual(payment.refunded_amount, Decimal("198.00"))
        self.assertEqual(payment.provider_payout_amount, Decimal("22.00"))
        self.assertIsNotNone(payment.released_at)

    def test_cancellation_without_schedule_refunds_in_full(self):
        _, _, booking = self.accepted_booking()
        self.authenticate(self.client_user)
        response = self.client.post(reverse("booking-cancel", args=[booking.id]))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        payment = booking.payments.get()
        self.assertEqual(payment.status, Payment.Status.REFUNDED)
        self.assertEqual(payment.refunded_amount, Decimal("220.00"))

    def test_late_window_and_retention_percentage_are_configurable(self):
        _, _, booking = self.accepted_booking()
        self.schedule_booking(booking, timezone.now() + timedelta(hours=30))
        with override_settings(
            LATE_CANCELLATION_WINDOW_HOURS=48,
            LATE_CANCELLATION_RETENTION_PERCENT="20",
        ):
            self.authenticate(self.client_user)
            response = self.client.post(
                reverse("booking-cancel", args=[booking.id])
            )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        payment = booking.payments.get()
        self.assertEqual(payment.status, Payment.Status.PARTIALLY_REFUNDED)
        self.assertEqual(payment.refunded_amount, Decimal("176.00"))
        self.assertEqual(payment.provider_payout_amount, Decimal("44.00"))

    def test_provider_cancellation_refunds_in_full_and_reopens_public_service(self):
        service_request, bid, booking = self.accepted_booking()
        self.schedule_booking(booking, timezone.now() + timedelta(hours=5))
        self.authenticate(self.provider_admin)
        response = self.client.post(reverse("booking-cancel", args=[booking.id]))
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        booking.refresh_from_db()
        payment = booking.payments.get()
        service_request.refresh_from_db()
        bid.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CANCELLED)
        self.assertEqual(booking.cancelled_by, Booking.Party.PROVIDER)
        self.assertEqual(payment.status, Payment.Status.REFUNDED)
        self.assertEqual(payment.refunded_amount, Decimal("220.00"))
        self.assertEqual(payment.provider_payout_amount, Decimal("0.00"))
        self.assertEqual(service_request.status, ServiceRequest.Status.OPEN)
        self.assertEqual(bid.status, Bid.Status.CANCELLED)

        # The Provider loses exact-address access and the request is biddable.
        self.authenticate(self.provider_admin)
        marketplace = self.client.get(
            reverse("marketplace-request-detail", args=[service_request.id])
        )
        self.assertEqual(marketplace.status_code, status.HTTP_200_OK)
        self.assertNotIn("address_line", marketplace.data)
        denied = self.client.get(
            reverse("service-request-detail", args=[service_request.id])
        )
        self.assertEqual(denied.status_code, status.HTTP_403_FORBIDDEN)
        rebid = self.submit_bid(service_request)
        self.assertEqual(rebid.status, Bid.Status.SUBMITTED)

    def test_provider_cancellation_marks_expired_public_service_expired(self):
        service_request, _, booking = self.accepted_booking()
        ServiceRequest.objects.filter(pk=service_request.pk).update(
            expires_at=timezone.now() - timedelta(hours=1)
        )
        self.authenticate(self.provider_admin)
        response = self.client.post(reverse("booking-cancel", args=[booking.id]))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        service_request.refresh_from_db()
        self.assertEqual(service_request.status, ServiceRequest.Status.EXPIRED)

    def test_visit_cancellation_uses_payment_rules_for_each_side(self):
        _, visit, _, booking = self.accepted_paid_visit(
            schedule_in=timedelta(hours=10)
        )
        self.authenticate(self.client_user)
        late = self.client.post(reverse("visit-cancel", args=[visit.id]))
        self.assertEqual(late.status_code, status.HTTP_200_OK, late.data)
        visit.refresh_from_db()
        booking.refresh_from_db()
        self.assertEqual(visit.status, ServiceRequest.Status.CANCELLED)
        self.assertEqual(booking.status, Booking.Status.CANCELLED)
        self.assertEqual(booking.cancelled_by, Booking.Party.CLIENT)
        self.assertEqual(
            booking.payments.get().status, Payment.Status.PARTIALLY_REFUNDED
        )

        _, visit_two, _, booking_two = self.accepted_paid_visit(
            schedule_in=timedelta(hours=5)
        )
        self.authenticate(self.provider_admin)
        provider_cancel = self.client.post(
            reverse("booking-cancel", args=[booking_two.id])
        )
        self.assertEqual(provider_cancel.status_code, status.HTTP_200_OK)
        visit_two.refresh_from_db()
        booking_two.refresh_from_db()
        self.assertEqual(visit_two.status, ServiceRequest.Status.CANCELLED)
        self.assertEqual(
            booking_two.payments.get().status, Payment.Status.REFUNDED
        )

    def test_cancellation_blocked_after_start_or_confirmation_window_opens(self):
        _, _, booking = self.accepted_booking(estimated_duration="01:00:00")
        self.schedule_booking(booking, timezone.now() - timedelta(minutes=5))
        self.authenticate(self.client_user)
        after_start = self.client.post(
            reverse("booking-cancel", args=[booking.id])
        )
        self.assertEqual(after_start.status_code, status.HTTP_409_CONFLICT)

        _, _, second = self.accepted_booking(estimated_duration="01:00:00")
        self.set_booking(
            second,
            start_datetime=timezone.now() + timedelta(hours=10),
            end_datetime=timezone.now() + timedelta(hours=11),
            status=Booking.Status.AWAITING_CONFIRMATION,
        )
        self.authenticate(self.client_user)
        window = self.client.post(reverse("booking-cancel", args=[second.id]))
        self.assertEqual(window.status_code, status.HTTP_409_CONFLICT)

    def test_cancellation_after_refund_or_completion_not_allowed(self):
        _, _, booking = self.accepted_booking()
        self.schedule_booking(booking, timezone.now() - timedelta(hours=2))
        self.authenticate(self.client_user)
        confirmed = self.client.post(
            reverse("booking-confirm-completion", args=[booking.id])
        )
        self.assertEqual(confirmed.status_code, status.HTTP_200_OK)
        cancelled = self.client.post(reverse("booking-cancel", args=[booking.id]))
        self.assertEqual(cancelled.status_code, status.HTTP_409_CONFLICT)

    def test_provider_cancellation_revokes_address_on_visit(self):
        source, visit, visit_bid, booking = self.accepted_paid_visit()
        self.authenticate(self.provider_admin)
        before = self.client.get(reverse("visit-detail", args=[visit.id]))
        self.assertIn("address_line", before.data)
        self.authenticate(self.provider_admin)
        cancelled = self.client.post(
            reverse("booking-cancel", args=[booking.id])
        )
        self.assertEqual(cancelled.status_code, status.HTTP_200_OK)
        after = self.client.get(reverse("visit-detail", args=[visit.id]))
        self.assertEqual(after.status_code, status.HTTP_200_OK)
        self.assertNotIn("address_line", after.data)
        bid_detail = self.client.get(reverse("bid-detail", args=[visit_bid.id]))
        self.assertNotIn("address_line", bid_detail.data)


class ConfirmationTests(RealignedFlowTestBase):
    def test_confirmation_before_window_opens_is_rejected(self):
        _, _, booking = self.accepted_booking(estimated_duration="02:00:00")
        self.schedule_booking(
            booking,
            timezone.now() + timedelta(hours=1),
            duration=timedelta(hours=2),
        )
        window = confirmation_window(booking)
        self.assertEqual(
            window[0], booking.start_datetime + timedelta(hours=2)
        )
        self.assertEqual(window[1], window[0] + timedelta(hours=48))
        self.authenticate(self.client_user)
        response = self.client.post(
            reverse("booking-confirm-completion", args=[booking.id])
        )
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.SCHEDULED)

    def test_visit_confirmation_window_opens_at_start(self):
        _, visit, _, booking = self.accepted_paid_visit()
        start = timezone.now() + timedelta(hours=1)
        self.schedule_booking(booking, start, duration=timedelta(minutes=30))
        window = confirmation_window(booking)
        self.assertEqual(window[0], start)
        self.assertEqual(window[1], start + timedelta(hours=48))
        self.authenticate(self.client_user)
        detail = self.client.get(reverse("booking-detail", args=[booking.id]))
        self.assertFalse(detail.data["confirmation_window_open"])
        self.assertEqual(
            parse_datetime(str(detail.data["confirmation_window_opens_at"])),
            start,
            detail.data["confirmation_window_opens_at"],
        )

        self.schedule_booking(booking, timezone.now() - timedelta(minutes=10))
        detail = self.client.get(reverse("booking-detail", args=[booking.id]))
        self.assertTrue(detail.data["confirmation_window_open"])
        self.assertEqual(detail.data["status"], Booking.Status.AWAITING_CONFIRMATION)

    def test_service_confirmation_opens_after_start_plus_estimated_duration(self):
        _, _, booking = self.accepted_booking(
            estimated_duration="02:00:00", warranty_days=30
        )
        now = timezone.now()
        self.schedule_booking(
            booking,
            now - timedelta(minutes=30),
            duration=timedelta(hours=2),
        )
        self.authenticate(self.client_user)
        early = self.client.post(
            reverse("booking-confirm-completion", args=[booking.id])
        )
        self.assertEqual(early.status_code, status.HTTP_409_CONFLICT)

        self.schedule_booking(
            booking,
            now - timedelta(hours=3),
            duration=timedelta(hours=2),
        )
        confirmed = self.client.post(
            reverse("booking-confirm-completion", args=[booking.id])
        )
        self.assertEqual(confirmed.status_code, status.HTTP_200_OK, confirmed.data)
        booking.refresh_from_db()
        payment = booking.payments.get()
        bid = booking.bid
        service_request = booking.service_request
        self.assertEqual(booking.status, Booking.Status.COMPLETED)
        self.assertEqual(payment.status, Payment.Status.RELEASED)
        self.assertEqual(payment.provider_payout_amount, Decimal("220.00"))
        self.assertEqual(payment.refunded_amount, Decimal("0.00"))
        self.assertIsNotNone(payment.released_at)
        self.assertEqual(service_request.status, ServiceRequest.Status.COMPLETED)
        self.assertIsNotNone(booking.warranty_expires_at)
        self.assertEqual(
            booking.warranty_expires_at.date(),
            (timezone.now() + timedelta(days=30)).date(),
        )
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.provider_admin,
                type=Notification.Type.BOOKING_COMPLETION_CONFIRMED,
                dedup_key=f"booking_completion_confirmed:{booking.id}",
            ).exists()
        )

    def test_visit_confirmation_pays_provider_and_completes_visit(self):
        _, visit, _, booking = self.accepted_paid_visit()
        self.schedule_booking(booking, timezone.now() - timedelta(minutes=20))
        self.authenticate(self.provider_admin)
        forbidden = self.client.post(
            reverse("booking-confirm-completion", args=[booking.id])
        )
        self.assertEqual(forbidden.status_code, status.HTTP_403_FORBIDDEN)

        self.authenticate(self.client_user)
        response = self.client.post(
            reverse("booking-confirm-completion", args=[booking.id])
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        visit.refresh_from_db()
        booking.refresh_from_db()
        self.assertEqual(visit.status, ServiceRequest.Status.COMPLETED)
        self.assertEqual(booking.status, Booking.Status.COMPLETED)
        payment = booking.payments.get()
        self.assertEqual(payment.status, Payment.Status.RELEASED)
        self.assertEqual(payment.provider_payout_amount, Decimal("50.00"))

    def test_confirmation_timeout_refunds_client_and_reopens_service(self):
        service_request, bid, booking = self.accepted_booking(
            estimated_duration="01:00:00"
        )
        self.schedule_booking(
            booking,
            timezone.now() - timedelta(hours=50),
            duration=timedelta(hours=1),
        )
        process_booking_deadlines()

        booking.refresh_from_db()
        payment = booking.payments.get()
        service_request.refresh_from_db()
        bid.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.REFUNDED)
        self.assertEqual(payment.status, Payment.Status.REFUNDED)
        self.assertEqual(payment.refunded_amount, Decimal("220.00"))
        self.assertEqual(payment.provider_payout_amount, Decimal("0.00"))
        self.assertEqual(service_request.status, ServiceRequest.Status.OPEN)
        self.assertEqual(bid.status, Bid.Status.CANCELLED)
        for recipient, suffix in (
            (self.client_user, "client"),
            (self.provider_admin, "provider"),
        ):
            self.assertTrue(
                Notification.objects.filter(
                    recipient=recipient,
                    type=Notification.Type.BOOKING_REFUNDED,
                    dedup_key=f"booking_refunded:{booking.id}:{suffix}",
                ).exists()
            )

        self.authenticate(self.client_user)
        late = self.client.post(
            reverse("booking-confirm-completion", args=[booking.id])
        )
        self.assertEqual(late.status_code, status.HTTP_409_CONFLICT)

    def test_confirmation_timeout_refunds_visit_and_cancels_it(self):
        _, visit, _, booking = self.accepted_paid_visit()
        self.schedule_booking(
            booking, timezone.now() - timedelta(hours=50)
        )
        process_booking_deadlines()
        booking.refresh_from_db()
        visit.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.REFUNDED)
        self.assertEqual(booking.payments.get().status, Payment.Status.REFUNDED)
        self.assertEqual(visit.status, ServiceRequest.Status.CANCELLED)

    def test_deadlines_open_confirmation_window_and_notify_both_parties(self):
        _, bid, booking = self.accepted_booking(estimated_duration="00:30:00")
        self.schedule_booking(
            booking,
            timezone.now() - timedelta(hours=1),
            duration=timedelta(minutes=30),
        )
        process_booking_deadlines()
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.AWAITING_CONFIRMATION)
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.client_user,
                type=Notification.Type.BOOKING_AWAITING_CONFIRMATION,
                dedup_key=f"booking_awaiting_confirmation:{booking.id}:open:client",
            ).exists()
        )
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.provider_admin,
                type=Notification.Type.BOOKING_AWAITING_CONFIRMATION,
                dedup_key=f"booking_awaiting_confirmation:{booking.id}:open:provider",
            ).exists()
        )

    def test_confirmation_window_hours_are_configurable_per_kind(self):
        _, _, service_booking = self.accepted_booking(estimated_duration="01:00:00")
        _, visit, _, visit_booking = self.accepted_paid_visit()
        now = timezone.now()
        self.schedule_booking(service_booking, now + timedelta(hours=1))
        self.schedule_booking(visit_booking, now + timedelta(hours=1))
        with override_settings(
            SERVICE_CONFIRMATION_WINDOW_HOURS=2,
            VISIT_CONFIRMATION_WINDOW_HOURS=5,
        ):
            service_window = confirmation_window(service_booking)
            visit_window = confirmation_window(visit_booking)
        self.assertEqual(
            service_window[1] - service_window[0], timedelta(hours=2)
        )
        self.assertEqual(visit_window[1] - visit_window[0], timedelta(hours=5))

    def test_client_denial_inside_window_refunds_and_revokes_address(self):
        service_request, bid, booking = self.accepted_booking(
            estimated_duration="01:00:00"
        )
        self.schedule_booking(booking, timezone.now() - timedelta(hours=2))
        self.authenticate(self.provider_admin)
        forbidden = self.client.post(
            reverse("booking-report-issue", args=[booking.id])
        )
        self.assertEqual(forbidden.status_code, status.HTTP_403_FORBIDDEN)

        self.authenticate(self.client_user)
        response = self.client.post(
            reverse("booking-report-issue", args=[booking.id])
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        booking.refresh_from_db()
        payment = booking.payments.get()
        service_request.refresh_from_db()
        bid.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.REFUNDED)
        self.assertEqual(booking.cancelled_by, Booking.Party.CLIENT)
        self.assertEqual(payment.status, Payment.Status.REFUNDED)
        self.assertEqual(payment.refunded_amount, Decimal("220.00"))
        self.assertEqual(service_request.status, ServiceRequest.Status.OPEN)
        self.assertEqual(bid.status, Bid.Status.CANCELLED)

        self.authenticate(self.provider_admin)
        bid_detail = self.client.get(reverse("bid-detail", args=[bid.id]))
        self.assertEqual(bid_detail.status_code, status.HTTP_200_OK)
        self.assertNotIn("address_line", bid_detail.data)
        marketplace = self.client.get(
            reverse("marketplace-request-detail", args=[service_request.id])
        )
        self.assertNotIn("address_line", marketplace.data)

    def test_client_denial_and_confirmation_denied_outside_window(self):
        _, _, booking = self.accepted_booking(estimated_duration="01:00:00")
        self.schedule_booking(
            booking,
            timezone.now() + timedelta(hours=5),
            duration=timedelta(hours=1),
        )
        self.authenticate(self.client_user)
        early = self.client.post(
            reverse("booking-report-issue", args=[booking.id])
        )
        self.assertEqual(early.status_code, status.HTTP_409_CONFLICT)

        _, _, late_booking = self.accepted_booking(estimated_duration="01:00:00")
        self.schedule_booking(
            late_booking,
            timezone.now() - timedelta(hours=55),
            duration=timedelta(hours=1),
        )
        late = self.client.post(
            reverse("booking-report-issue", args=[late_booking.id])
        )
        self.assertEqual(late.status_code, status.HTTP_409_CONFLICT)
        late_booking.refresh_from_db()
        self.assertEqual(late_booking.status, Booking.Status.REFUNDED)


class ReviewEligibilityTests(RealignedFlowTestBase):
    def review(self, service_request, rating=5):
        self.authenticate(self.client_user)
        return self.client.post(
            reverse("service-request-review", args=[service_request.id]),
            {"rating": rating, "comment": "Experience."},
            format="json",
        )

    def test_review_allowed_after_completed_and_after_refunded(self):
        completed_request, _, completed_booking = self.accepted_booking(
            estimated_duration="01:00:00"
        )
        self.schedule_booking(
            completed_booking, timezone.now() - timedelta(hours=2)
        )
        self.authenticate(self.client_user)
        confirm = self.client.post(
            reverse("booking-confirm-completion", args=[completed_booking.id])
        )
        self.assertEqual(confirm.status_code, status.HTTP_200_OK)
        created = self.review(completed_request)
        self.assertEqual(created.status_code, status.HTTP_201_CREATED, created.data)

        refunded_request, _, refunded_booking = self.accepted_booking(
            estimated_duration="01:00:00"
        )
        self.schedule_booking(
            refunded_booking, timezone.now() - timedelta(hours=2)
        )
        self.authenticate(self.client_user)
        denied = self.client.post(
            reverse("booking-report-issue", args=[refunded_booking.id])
        )
        self.assertEqual(denied.status_code, status.HTTP_200_OK)
        created_refunded = self.review(refunded_request)
        self.assertEqual(
            created_refunded.status_code, status.HTTP_201_CREATED,
            created_refunded.data,
        )
        self.assertEqual(
            created_refunded.data["provider"], self.provider.id
        )

    def test_review_not_allowed_after_cancelled_or_expired(self):
        cancelled_request, _, booking = self.accepted_booking()
        self.authenticate(self.client_user)
        cancel = self.client.post(reverse("booking-cancel", args=[booking.id]))
        self.assertEqual(cancel.status_code, status.HTTP_200_OK)
        cancelled_review = self.review(cancelled_request)
        self.assertEqual(cancelled_review.status_code, status.HTTP_409_CONFLICT)

        expired_request = self.create_request(title="Expired request")
        ServiceRequest.objects.filter(pk=expired_request.pk).update(
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        expired_request.refresh_from_db()
        close_if_expired(expired_request)
        expired_review = self.review(expired_request)
        self.assertEqual(expired_review.status_code, status.HTTP_409_CONFLICT)
