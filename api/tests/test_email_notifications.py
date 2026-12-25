"""Transactional email delivery tests for critical notification events."""

from datetime import timedelta
from unittest.mock import patch

from django.core import mail
from django.core.mail.backends.locmem import EmailBackend
from django.db import transaction
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from ..models import (
    Bid,
    Booking,
    Notification,
    NotificationDelivery,
    NotificationPreference,
    ScheduleProposal,
    Visit,
)
from ..services.bookings import process_booking_deadlines
from ..services.notifications import notify, process_notifications
from .common import ServiceRequestTestBase
from .test_warranty import WarrantyTestBase


class EmailEventTestBase(ServiceRequestTestBase):
    def accept_bid(self, bid, user=None):
        self.authenticate(user or self.client_user)
        response = self.client.post(reverse("bid-accept", args=[bid.id]))
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        return response

    def pay_booking(self, booking):
        self.authenticate(self.client_user)
        response = self.client.post(reverse("booking-pay", args=[booking.id]))
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        booking.refresh_from_db()
        return response

    def accepted_booking(self, pay=False, **bid_overrides):
        service_request = self.create_request()
        bid = self.submit_bid(service_request, **bid_overrides)
        self.accept_bid(bid)
        booking = Booking.objects.get(bid=bid)
        if pay:
            self.pay_booking(booking)
        return service_request, bid, booking

    def accepted_visit(self, pay=False):
        service_request = self.create_request()
        self.authenticate(self.provider_admin)
        visit_response = self.client.post(
            reverse("service-request-visits", args=[service_request.id]),
            {
                "provider_id": self.provider.id,
                "price": "50.00",
                "conditions": "Visit conditions.",
                "estimated_duration": "01:00:00",
                "estimated_service_value": "180.00",
                "service_value_note": "Parts quoted separately.",
            },
            format="json",
        )
        self.assertEqual(
            visit_response.status_code, status.HTTP_201_CREATED, visit_response.data
        )
        visit = Visit.objects.get(pk=visit_response.data["id"])
        bid = visit.bids.get()
        self.accept_bid(bid)
        booking = Booking.objects.get(bid=bid)
        if pay:
            self.pay_booking(booking)
        return service_request, visit, booking

    def email_deliveries(self, notification_type, recipient=None):
        queryset = NotificationDelivery.objects.filter(
            channel=NotificationDelivery.Channel.EMAIL,
            notification__type=notification_type,
        )
        if recipient is not None:
            queryset = queryset.filter(notification__recipient=recipient)
        return queryset

    def clear_pending_work(self):
        NotificationDelivery.objects.all().delete()
        Notification.objects.all().delete()
        mail.outbox = []


class EmailDeliveryMechanicsTests(EmailEventTestBase):
    def test_notify_creates_email_delivery_only_for_critical_events(self):
        critical = notify(
            self.client_user,
            Notification.Type.BID_ACCEPTED,
            dedup_key="critical-event",
        )
        non_critical = notify(
            self.client_user,
            Notification.Type.BID_RECEIVED,
            dedup_key="non-critical-event",
        )

        self.assertTrue(
            NotificationDelivery.objects.filter(
                notification=critical,
                channel=NotificationDelivery.Channel.EMAIL,
                status=NotificationDelivery.Status.PENDING,
            ).exists()
        )
        self.assertFalse(
            NotificationDelivery.objects.filter(
                notification=non_critical,
                channel=NotificationDelivery.Channel.EMAIL,
            ).exists()
        )
        self.assertEqual(len(mail.outbox), 0)

    def test_worker_sends_text_and_html_once_even_with_push_disabled(self):
        NotificationPreference.objects.create(
            user=self.client_user, push_enabled=False
        )
        notification = notify(
            self.client_user,
            Notification.Type.BOOKING_CANCELLED,
            data={
                "booking_id": 42,
                "address_line": "Rua Secreta, 999",
                "refunded_amount": "987.65",
            },
            dedup_key="send-email-once",
            title="Booking cancelled with late-cancellation fee",
            body="Refunded 987.65; retained 109.74.",
        )

        counts = process_notifications()
        self.assertEqual(counts[NotificationDelivery.Status.SENT], 1)
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, [self.client_user.email])
        self.assertIn("Booking cancelled with late-cancellation fee", message.subject)
        self.assertIn("Booking #42", message.body)
        self.assertEqual(message.alternatives[0][1], "text/html")
        html = message.alternatives[0][0]
        self.assertIn("<html", html)
        self.assertIn("Booking #42", html)
        for content in (message.body, html):
            self.assertNotIn("Rua Secreta", content)
            self.assertNotIn("987.65", content)
            self.assertNotIn("109.74", content)

        self.assertFalse(
            NotificationDelivery.objects.filter(
                notification=notification,
                channel=NotificationDelivery.Channel.PUSH,
                status=NotificationDelivery.Status.PENDING,
            ).exists()
        )
        email_delivery = NotificationDelivery.objects.get(
            notification=notification,
            channel=NotificationDelivery.Channel.EMAIL,
        )
        self.assertEqual(email_delivery.status, NotificationDelivery.Status.SENT)
        self.assertIsNotNone(email_delivery.sent_at)

        process_notifications()
        self.assertEqual(len(mail.outbox), 1)

    def test_rolled_back_transaction_queues_and_sends_nothing(self):
        with self.assertRaises(RuntimeError):
            with transaction.atomic():
                notify(
                    self.client_user,
                    Notification.Type.BOOKING_PAID,
                    dedup_key="rolled-back-event",
                )
                raise RuntimeError("abort")

        self.assertFalse(
            Notification.objects.filter(dedup_key="rolled-back-event").exists()
        )
        self.assertFalse(
            NotificationDelivery.objects.filter(
                notification__dedup_key="rolled-back-event"
            ).exists()
        )
        process_notifications()
        self.assertEqual(len(mail.outbox), 0)

    def test_email_failure_is_recorded_retried_and_does_not_break_api(self):
        service_request = self.create_request()
        bid = self.submit_bid(service_request)

        with patch.object(
            EmailBackend,
            "send_messages",
            side_effect=RuntimeError("SMTP unavailable"),
        ):
            self.authenticate(self.client_user)
            accepted = self.client.post(reverse("bid-accept", args=[bid.id]))
            self.assertEqual(accepted.status_code, status.HTTP_200_OK)
            self.assertEqual(len(mail.outbox), 0)

            counts = process_notifications()
            self.assertGreaterEqual(counts[NotificationDelivery.Status.FAILED], 1)
            self.assertEqual(len(mail.outbox), 0)

        delivery = self.email_deliveries(
            Notification.Type.BID_ACCEPTED, self.client_user
        ).get()
        self.assertEqual(delivery.status, NotificationDelivery.Status.FAILED)
        self.assertEqual(delivery.attempts, 1)
        self.assertIn("SMTP unavailable", delivery.last_error)
        self.assertGreater(delivery.scheduled_for, timezone.now())

        # Not due yet; a second immediate run must not retry.
        process_notifications()
        self.assertEqual(delivery.attempts, 1)

        NotificationDelivery.objects.filter(
            channel=NotificationDelivery.Channel.EMAIL,
            status=NotificationDelivery.Status.FAILED,
        ).update(scheduled_for=timezone.now() - timedelta(seconds=1))
        process_notifications()
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, NotificationDelivery.Status.SENT)
        self.assertEqual(delivery.attempts, 2)
        recipients = {message.to[0] for message in mail.outbox}
        self.assertIn(self.client_user.email, recipients)
        self.assertIn(self.provider_admin.email, recipients)

class CriticalEventRecipientTests(EmailEventTestBase):
    def test_service_bid_acceptance_emails_both_parties(self):
        _, bid, _ = self.accepted_booking()

        self.assertEqual(
            self.email_deliveries(
                Notification.Type.BID_ACCEPTED, self.client_user
            ).count(),
            1,
        )
        self.assertEqual(
            self.email_deliveries(
                Notification.Type.BID_ACCEPTED, self.provider_admin
            ).count(),
            1,
        )
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.client_user,
                type=Notification.Type.BID_ACCEPTED,
                dedup_key=f"bid_accepted:{bid.id}",
            ).exists()
        )
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.provider_admin,
                type=Notification.Type.BID_ACCEPTED,
                dedup_key=f"bid_accepted:{bid.id}",
            ).exists()
        )
        self.assertEqual(len(mail.outbox), 0)

        process_notifications()
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(
            {message.to[0] for message in mail.outbox},
            {self.client_user.email, self.provider_admin.email},
        )

    def test_visit_acceptance_sends_one_email_per_recipient(self):
        _, visit, bid = self.accepted_visit()

        self.assertTrue(
            Notification.objects.filter(
                recipient=self.provider_admin,
                type=Notification.Type.BID_ACCEPTED,
                dedup_key=f"bid_accepted:{bid.id}",
            ).exists()
        )
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.provider_admin,
                type=Notification.Type.VISIT_ACCEPTED,
                dedup_key=f"visit_accepted:{visit.id}:{bid.id}",
            ).exists()
        )
        self.assertEqual(
            self.email_deliveries(
                Notification.Type.BID_ACCEPTED, self.client_user
            ).count(),
            1,
        )
        self.assertEqual(
            self.email_deliveries(
                Notification.Type.BID_ACCEPTED, self.provider_admin
            ).count(),
            1,
        )
        self.assertFalse(
            self.email_deliveries(Notification.Type.VISIT_ACCEPTED).exists()
        )
        self.assertEqual(
            NotificationDelivery.objects.filter(
                channel=NotificationDelivery.Channel.EMAIL,
                notification__recipient=self.provider_admin,
            ).count(),
            1,
        )

        process_notifications()
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(
            {message.to[0] for message in mail.outbox},
            {self.client_user.email, self.provider_admin.email},
        )

    def test_booking_paid_emails_both_parties_without_payment_data(self):
        _, _, booking = self.accepted_booking(pay=True)
        self.assertEqual(
            self.email_deliveries(
                Notification.Type.BOOKING_PAID, self.client_user
            ).count(),
            1,
        )
        self.assertEqual(
            self.email_deliveries(
                Notification.Type.BOOKING_PAID, self.provider_admin
            ).count(),
            1,
        )
        # Process only the booking-paid deliveries for this focused check.
        self.email_deliveries(Notification.Type.BOOKING_PAID).update(
            status=NotificationDelivery.Status.PENDING,
            scheduled_for=timezone.now(),
        )
        NotificationDelivery.objects.exclude(
            notification__type=Notification.Type.BOOKING_PAID
        ).delete()
        mail.outbox = []
        process_notifications()
        self.assertEqual(len(mail.outbox), 2)
        for message in mail.outbox:
            self.assertNotIn("220.00", message.body)
            self.assertNotIn("220.00", message.alternatives[0][0])

    def test_schedule_accepted_on_first_date_and_reschedule_emails_both(self):
        _, _, booking = self.accepted_booking(pay=True)
        first_start = timezone.now() + timedelta(days=2)
        self.authenticate(self.client_user)
        proposed = self.client.post(
            reverse("booking-schedule-proposals", args=[booking.id]),
            {"proposed_start": first_start.isoformat()},
            format="json",
        )
        self.assertEqual(proposed.status_code, status.HTTP_201_CREATED)
        first_proposal = ScheduleProposal.objects.get(pk=proposed.data["id"])
        self.authenticate(self.provider_admin)
        accepted = self.client.post(
            reverse("schedule-proposal-accept", args=[first_proposal.id])
        )
        self.assertEqual(accepted.status_code, status.HTTP_200_OK)

        for recipient in (self.client_user, self.provider_admin):
            self.assertEqual(
                self.email_deliveries(
                    Notification.Type.SCHEDULE_ACCEPTED, recipient
                ).count(),
                1,
            )

        reschedule_start = timezone.now() + timedelta(days=1)
        self.authenticate(self.provider_admin)
        rescheduled = self.client.post(
            reverse("booking-schedule-proposals", args=[booking.id]),
            {"proposed_start": reschedule_start.isoformat()},
            format="json",
        )
        self.assertEqual(rescheduled.status_code, status.HTTP_201_CREATED)
        second_proposal = ScheduleProposal.objects.get(pk=rescheduled.data["id"])
        self.authenticate(self.client_user)
        accepted_reschedule = self.client.post(
            reverse("schedule-proposal-accept", args=[second_proposal.id])
        )
        self.assertEqual(accepted_reschedule.status_code, status.HTTP_200_OK)

        for recipient in (self.client_user, self.provider_admin):
            self.assertEqual(
                self.email_deliveries(
                    Notification.Type.SCHEDULE_ACCEPTED, recipient
                ).count(),
                2,
            )

    def test_confirmation_window_open_emails_client_only(self):
        _, _, booking = self.accepted_booking(pay=True)
        now = timezone.now()
        Booking.objects.filter(pk=booking.pk).update(
            start_datetime=now - timedelta(hours=2),
            end_datetime=now - timedelta(hours=1),
            status=Booking.Status.SCHEDULED,
        )
        self.clear_pending_work()

        process_booking_deadlines()
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.AWAITING_CONFIRMATION)
        self.assertEqual(
            self.email_deliveries(
                Notification.Type.BOOKING_AWAITING_CONFIRMATION, self.client_user
            ).count(),
            1,
        )
        self.assertFalse(
            self.email_deliveries(
                Notification.Type.BOOKING_AWAITING_CONFIRMATION, self.provider_admin
            ).exists()
        )
        # In-app notification is preserved for the provider without an email.
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.provider_admin,
                type=Notification.Type.BOOKING_AWAITING_CONFIRMATION,
            ).exists()
        )

        process_notifications()
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.client_user.email])

    def test_completion_confirmed_emails_both_parties(self):
        _, _, booking = self.accepted_booking(pay=True)
        now = timezone.now()
        Booking.objects.filter(pk=booking.pk).update(
            start_datetime=now - timedelta(hours=2),
            end_datetime=now - timedelta(hours=1),
            status=Booking.Status.AWAITING_CONFIRMATION,
        )
        self.clear_pending_work()
        self.authenticate(self.client_user)
        confirmed = self.client.post(
            reverse("booking-confirm-completion", args=[booking.id])
        )
        self.assertEqual(confirmed.status_code, status.HTTP_200_OK)

        for recipient in (self.client_user, self.provider_admin):
            self.assertEqual(
                self.email_deliveries(
                    Notification.Type.BOOKING_COMPLETION_CONFIRMED, recipient
                ).count(),
                1,
            )
        self.assertEqual(len(mail.outbox), 0)
        process_notifications()
        self.assertEqual(len(mail.outbox), 2)

    def test_late_cancellation_emails_both_parties_without_amounts_or_address(self):
        _, _, booking = self.accepted_booking(pay=True)
        Booking.objects.filter(pk=booking.pk).update(
            start_datetime=timezone.now() + timedelta(hours=3),
            end_datetime=timezone.now() + timedelta(hours=4),
            status=Booking.Status.SCHEDULED,
        )
        self.clear_pending_work()
        self.authenticate(self.client_user)
        cancelled = self.client.post(reverse("booking-cancel", args=[booking.id]))
        self.assertEqual(cancelled.status_code, status.HTTP_200_OK, cancelled.data)

        for recipient in (self.client_user, self.provider_admin):
            self.assertEqual(
                self.email_deliveries(
                    Notification.Type.BOOKING_CANCELLED, recipient
                ).count(),
                1,
            )
        process_notifications()
        self.assertEqual(len(mail.outbox), 2)
        for message in mail.outbox:
            self.assertIn("Booking cancelled", message.subject)
            for content in (message.body, message.alternatives[0][0]):
                self.assertNotIn("Rua dos Pinheiros", content)
                self.assertNotIn("220.00", content)
                self.assertNotIn("198.00", content)
                self.assertNotIn("22.00", content)

    def test_booking_refund_emails_both_parties(self):
        _, _, booking = self.accepted_booking(pay=True)
        now = timezone.now()
        Booking.objects.filter(pk=booking.pk).update(
            start_datetime=now - timedelta(hours=50),
            end_datetime=now - timedelta(hours=48),
            status=Booking.Status.SCHEDULED,
        )
        self.clear_pending_work()
        process_booking_deadlines()
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.REFUNDED)
        for recipient in (self.client_user, self.provider_admin):
            self.assertEqual(
                self.email_deliveries(
                    Notification.Type.BOOKING_REFUNDED, recipient
                ).count(),
                1,
            )
        # The same deadline run also queued the confirmation-window-open email.
        NotificationDelivery.objects.exclude(
            notification__type=Notification.Type.BOOKING_REFUNDED
        ).delete()
        process_notifications()
        self.assertEqual(len(mail.outbox), 2)


class WarrantyEmailEventTests(WarrantyTestBase):
    def test_warranty_opened_emails_provider_admins_and_resolution_emails_both(self):
        _, _, booking = self.create_accepted_booking(warranty_days=60)
        self.complete_booking(booking)
        self.authenticate(self.client_user)
        opened = self.client.post(
            reverse("booking-warranty-claims", args=[booking.id]),
            {"description": "The tap is leaking again."},
            format="json",
        )
        self.assertEqual(opened.status_code, status.HTTP_201_CREATED)
        claim_id = opened.data["id"]

        opened_emails = NotificationDelivery.objects.filter(
            channel=NotificationDelivery.Channel.EMAIL,
            notification__type=Notification.Type.WARRANTY_CLAIM_OPENED,
        )
        self.assertEqual(opened_emails.count(), 1)
        self.assertEqual(
            opened_emails.get().notification.recipient, self.provider_admin
        )

        self.authenticate(self.provider_admin)
        self.client.post(
            reverse("warranty-claim-respond", args=[claim_id]),
            {"provider_response": "We will inspect it."},
            format="json",
        )
        NotificationDelivery.objects.all().delete()
        Notification.objects.all().delete()
        mail.outbox = []
        self.authenticate(self.client_user)
        resolved = self.client.post(
            reverse("warranty-claim-resolve", args=[claim_id]),
            {"resolution": "Fixed.", "status": "resolved"},
            format="json",
        )
        self.assertEqual(resolved.status_code, status.HTTP_200_OK)

        for recipient in (self.client_user, self.provider_admin):
            self.assertEqual(
                NotificationDelivery.objects.filter(
                    channel=NotificationDelivery.Channel.EMAIL,
                    notification__type=Notification.Type.WARRANTY_CLAIM_RESOLVED,
                    notification__recipient=recipient,
                ).count(),
                1,
            )
        process_notifications()
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(
            {message.to[0] for message in mail.outbox},
            {self.client_user.email, self.provider_admin.email},
        )
