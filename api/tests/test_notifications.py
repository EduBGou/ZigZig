"""Notification service, delivery processing, endpoints and event trigger tests."""

from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from ..models import (
    Bid,
    Booking,
    Device,
    MatchAlertPreference,
    Notification,
    NotificationDelivery,
    NotificationPreference,
    ProviderServiceArea,
    ProviderSpecialty,
    RequestMatch,
)
from ..services import fcm
from ..services.matching import match_service_request
from ..services.notifications import (
    MAX_DELIVERY_ATTEMPTS,
    notify,
    process_notifications,
)
from .common import ServiceRequestTestBase
from .test_warranty import WarrantyTestBase


class NotificationServiceTests(ServiceRequestTestBase):
    def test_notify_is_idempotent_per_recipient_and_dedup_key(self):
        first = notify(
            self.client_user,
            Notification.Type.SYSTEM,
            data={"key": "value"},
            dedup_key="same-event",
            title="Hello",
            body="World",
        )
        second = notify(
            self.client_user,
            Notification.Type.SYSTEM,
            data={"key": "different"},
            dedup_key="same-event",
            title="Ignored duplicate",
            body="Ignored duplicate",
        )

        self.assertEqual(first.pk, second.pk)
        self.assertEqual(
            Notification.objects.filter(
                recipient=self.client_user, dedup_key="same-event"
            ).count(),
            1,
        )
        self.assertEqual(first.type, Notification.Type.SYSTEM)
        self.assertEqual(first.title, "Hello")
        self.assertEqual(first.body, "World")
        self.assertEqual(first.data, {"key": "value"})
        self.assertEqual(
            NotificationDelivery.objects.filter(notification=first).count(), 1
        )

    def test_push_disabled_still_creates_in_app_notification(self):
        NotificationPreference.objects.create(
            user=self.client_user, push_enabled=False
        )

        notification = notify(
            self.client_user,
            Notification.Type.BID_RECEIVED,
            dedup_key="push-disabled",
        )

        self.assertTrue(
            Notification.objects.filter(
                pk=notification.pk, recipient=self.client_user
            ).exists()
        )
        delivery = NotificationDelivery.objects.get(notification=notification)
        self.assertEqual(delivery.status, NotificationDelivery.Status.IGNORED)
        self.assertIn("disabled", delivery.last_error)

    def test_http_events_enqueue_but_never_call_fcm(self):
        Device.objects.create(
            user=self.client_user,
            registration_id="device-token-1",
            id_type=Device.IdType.TOKEN,
            platform=Device.Platform.ANDROID,
        )

        with patch("api.services.fcm.send_push") as external_send:
            service_request = self.create_request()
            bid = self.submit_bid(service_request)
            external_send.assert_not_called()

        notification = Notification.objects.get(
            recipient=self.client_user,
            type=Notification.Type.BID_RECEIVED,
            dedup_key=f"bid_received:{bid.id}",
        )
        self.assertEqual(
            NotificationDelivery.objects.get(notification=notification).status,
            NotificationDelivery.Status.PENDING,
        )


class DeviceEndpointTests(ServiceRequestTestBase):
    def test_register_reassign_and_remove_device(self):
        self.authenticate(self.client_user)
        created = self.client.post(
            reverse("devices"),
            {
                "registration_id": "fcm-token-123",
                "id_type": Device.IdType.TOKEN,
                "platform": Device.Platform.ANDROID,
            },
            format="json",
        )
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        device = Device.objects.get(registration_id="fcm-token-123")
        self.assertEqual(device.user, self.client_user)
        self.assertIsNotNone(device.last_seen_at)

        self.authenticate(self.other_client)
        reassigned = self.client.post(
            reverse("devices"),
            {
                "registration_id": "fcm-token-123",
                "id_type": Device.IdType.TOKEN,
                "platform": Device.Platform.IOS,
            },
            format="json",
        )
        self.assertEqual(reassigned.status_code, status.HTTP_200_OK)
        self.assertEqual(Device.objects.filter(registration_id="fcm-token-123").count(), 1)
        device.refresh_from_db()
        self.assertEqual(device.user, self.other_client)
        self.assertEqual(device.platform, Device.Platform.IOS)

        self.authenticate(self.client_user)
        forbidden = self.client.delete(reverse("device-detail", args=[device.id]))
        self.assertEqual(forbidden.status_code, status.HTTP_403_FORBIDDEN)
        self.assertTrue(Device.objects.filter(pk=device.pk).exists())

        self.authenticate(self.other_client)
        removed = self.client.delete(reverse("device-detail", args=[device.id]))
        self.assertEqual(removed.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Device.objects.filter(pk=device.pk).exists())

    def test_device_endpoints_require_authentication(self):
        self.authenticate(None)
        response = self.client.post(
            reverse("devices"),
            {
                "registration_id": "token",
                "platform": Device.Platform.ANDROID,
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


class NotificationEndpointTests(ServiceRequestTestBase):
    def setUp(self):
        super().setUp()
        self.client_unread = notify(
            self.client_user,
            Notification.Type.SYSTEM,
            dedup_key="client-unread",
            title="Unread",
            body="Unread body",
        )
        self.client_read = notify(
            self.client_user,
            Notification.Type.SYSTEM,
            dedup_key="client-read",
            title="Read",
            body="Read body",
        )
        self.client_read.read_at = timezone.now()
        self.client_read.save(update_fields=["read_at"])
        self.other_notification = notify(
            self.other_client,
            Notification.Type.SYSTEM,
            dedup_key="other-unread",
        )

    def test_list_filters_unread_and_counts(self):
        self.authenticate(self.client_user)
        listing = self.client.get(reverse("notifications"))
        self.assertEqual(listing.status_code, status.HTTP_200_OK)
        self.assertEqual(listing.data["count"], 2)
        self.assertEqual(
            {item["id"] for item in listing.data["results"]},
            {self.client_unread.id, self.client_read.id},
        )

        unread = self.client.get(reverse("notifications"), {"unread": "true"})
        self.assertEqual(unread.status_code, status.HTTP_200_OK)
        self.assertEqual(unread.data["count"], 1)
        self.assertEqual(unread.data["results"][0]["id"], self.client_unread.id)
        self.assertFalse(unread.data["results"][0]["is_read"])

        invalid = self.client.get(reverse("notifications"), {"unread": "maybe"})
        self.assertEqual(invalid.status_code, status.HTTP_400_BAD_REQUEST)

        count = self.client.get(reverse("notifications-unread-count"))
        self.assertEqual(count.status_code, status.HTTP_200_OK)
        self.assertEqual(count.data["unread_count"], 1)

    def test_mark_read_enforces_ownership(self):
        self.authenticate(self.other_client)
        forbidden = self.client.post(
            reverse("notification-read", args=[self.client_unread.id])
        )
        self.assertEqual(forbidden.status_code, status.HTTP_403_FORBIDDEN)
        self.client_unread.refresh_from_db()
        self.assertIsNone(self.client_unread.read_at)

        self.authenticate(self.client_user)
        response = self.client.post(
            reverse("notification-read", args=[self.client_unread.id])
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["is_read"])
        self.assertIsNotNone(response.data["read_at"])

    def test_mark_all_read_only_updates_current_user(self):
        self.authenticate(self.client_user)
        response = self.client.post(reverse("notifications-read-all"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["updated"], 1)

        self.client_unread.refresh_from_db()
        self.assertIsNotNone(self.client_unread.read_at)
        self.other_notification.refresh_from_db()
        self.assertIsNone(self.other_notification.read_at)

    def test_notification_endpoints_require_authentication(self):
        self.authenticate(None)
        self.assertEqual(
            self.client.get(reverse("notifications")).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        self.assertEqual(
            self.client.get(reverse("notifications-unread-count")).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )


class PreferenceEndpointTests(ServiceRequestTestBase):
    def test_user_notification_preferences_get_and_patch(self):
        self.authenticate(self.client_user)
        response = self.client.get(reverse("user-notification-preferences"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["push_enabled"])
        self.assertEqual(response.data["timezone"], "UTC")

        updated = self.client.patch(
            reverse("user-notification-preferences"),
            {"push_enabled": False, "timezone": "America/Sao_Paulo"},
            format="json",
        )
        self.assertEqual(updated.status_code, status.HTTP_200_OK)
        self.assertFalse(updated.data["push_enabled"])
        self.assertEqual(updated.data["timezone"], "America/Sao_Paulo")
        preference = NotificationPreference.objects.get(user=self.client_user)
        self.assertFalse(preference.push_enabled)
        self.assertEqual(preference.timezone, "America/Sao_Paulo")

        invalid = self.client.patch(
            reverse("user-notification-preferences"),
            {"timezone": "Not/AZone"},
            format="json",
        )
        self.assertEqual(invalid.status_code, status.HTTP_400_BAD_REQUEST)

    def test_provider_match_alert_preferences_admin_only(self):
        url = reverse("match-alert-preferences", args=[self.provider.id])
        self.authenticate(self.provider_admin)
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["is_active"])
        self.assertEqual(response.data["frequency"], MatchAlertPreference.Frequency.INSTANT)

        updated = self.client.patch(
            url,
            {
                "is_active": False,
                "frequency": MatchAlertPreference.Frequency.WEEKLY,
                "min_budget": "250.00",
                "keywords": ["apartment", "cleaning"],
            },
            format="json",
        )
        self.assertEqual(updated.status_code, status.HTTP_200_OK)
        self.assertFalse(updated.data["is_active"])
        self.assertEqual(updated.data["frequency"], MatchAlertPreference.Frequency.WEEKLY)
        self.assertEqual(updated.data["keywords"], ["apartment", "cleaning"])
        preference = MatchAlertPreference.objects.get(provider=self.provider)
        self.assertEqual(str(preference.min_budget), "250.00")

        self.authenticate(self.other_client)
        forbidden_get = self.client.get(url)
        self.assertEqual(forbidden_get.status_code, status.HTTP_403_FORBIDDEN)
        forbidden_patch = self.client.patch(
            url, {"frequency": "daily"}, format="json"
        )
        self.assertEqual(forbidden_patch.status_code, status.HTTP_403_FORBIDDEN)

        legacy_url = reverse(
            "provider-notification-preferences", args=[self.provider.id]
        )
        self.authenticate(self.provider_admin)
        self.assertEqual(self.client.get(legacy_url).status_code, status.HTTP_200_OK)


class EventNotificationTests(ServiceRequestTestBase):
    def enable_matching(self):
        ProviderSpecialty.objects.create(
            provider=self.provider, service=self.service
        )
        ProviderServiceArea.objects.create(
            provider=self.provider, city="Sao Paulo", state="SP"
        )

    def accept_bid(self, service_request):
        bid = self.submit_bid(service_request)
        self.authenticate(self.client_user)
        response = self.client.post(reverse("bid-accept", args=[bid.id]))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        booking = Booking.objects.get(bid=bid, kind=Booking.Kind.EXECUTION)
        return bid, booking

    def test_request_creation_matches_provider_and_creates_one_notification(self):
        self.enable_matching()
        with patch("api.services.fcm.send_push") as external_send:
            service_request = self.create_request()
            self.assertEqual(
                RequestMatch.objects.filter(
                    service_request=service_request, provider=self.provider
                ).count(),
                1,
            )
            self.assertEqual(
                Notification.objects.filter(
                    recipient=self.provider_admin,
                    type=Notification.Type.REQUEST_MATCHED,
                ).count(),
                1,
            )
            external_send.assert_not_called()

        match_service_request(service_request)
        self.assertEqual(
            RequestMatch.objects.filter(
                service_request=service_request, provider=self.provider
            ).count(),
            1,
        )
        self.assertEqual(
            Notification.objects.filter(
                recipient=self.provider_admin,
                type=Notification.Type.REQUEST_MATCHED,
            ).count(),
            1,
        )
        self.assertIsNotNone(
            RequestMatch.objects.get(
                service_request=service_request, provider=self.provider
            ).notified_at
        )

    def test_match_alert_filters_and_disabled_alerts_keep_in_app(self):
        self.enable_matching()
        MatchAlertPreference.objects.create(
            provider=self.provider,
            is_active=False,
            min_budget="500.00",
            keywords=["apartment"],
        )
        excluded_budget = self.create_request()
        self.assertFalse(
            RequestMatch.objects.filter(
                service_request=excluded_budget, provider=self.provider
            ).exists()
        )
        self.assertFalse(
            Notification.objects.filter(
                recipient=self.provider_admin,
                type=Notification.Type.REQUEST_MATCHED,
            ).exists()
        )

        excluded_keywords = self.create_request(
            title="Garden work",
            description="Trim the hedges.",
            budget_min="600.00",
            budget_max="900.00",
        )
        self.assertFalse(
            RequestMatch.objects.filter(
                service_request=excluded_keywords, provider=self.provider
            ).exists()
        )

        included = self.create_request(
            title="Deep clean apartment",
            description="Clean the apartment thoroughly.",
            budget_min="600.00",
            budget_max="900.00",
        )
        self.assertTrue(
            RequestMatch.objects.filter(
                service_request=included, provider=self.provider
            ).exists()
        )
        notification = Notification.objects.get(
            recipient=self.provider_admin,
            type=Notification.Type.REQUEST_MATCHED,
        )
        self.assertEqual(notification.data["service_request_id"], included.id)
        self.assertEqual(
            NotificationDelivery.objects.get(notification=notification).status,
            NotificationDelivery.Status.IGNORED,
        )

    def test_daily_and_weekly_match_summary_commands_are_idempotent(self):
        self.enable_matching()
        preference = MatchAlertPreference.objects.create(
            provider=self.provider,
            frequency=MatchAlertPreference.Frequency.DAILY,
        )
        service_request = self.create_request()
        self.assertFalse(
            Notification.objects.filter(
                recipient=self.provider_admin,
                type=Notification.Type.REQUEST_MATCHED,
            ).exists()
        )

        output = StringIO()
        call_command("send_match_summaries", stdout=output)
        self.assertIn("Sent 1 match summary", output.getvalue())
        notification = Notification.objects.get(
            recipient=self.provider_admin,
            type=Notification.Type.REQUEST_MATCHED,
        )
        self.assertEqual(notification.title, "Daily match summary")
        self.assertEqual(
            notification.data["service_request_ids"], [service_request.id]
        )
        match = RequestMatch.objects.get(
            service_request=service_request, provider=self.provider
        )
        self.assertIsNotNone(match.notified_at)

        call_command("send_match_summaries", stdout=StringIO())
        self.assertEqual(
            Notification.objects.filter(
                recipient=self.provider_admin,
                type=Notification.Type.REQUEST_MATCHED,
            ).count(),
            1,
        )

        preference.frequency = MatchAlertPreference.Frequency.WEEKLY
        preference.save(update_fields=["frequency"])
        match.notified_at = None
        match.save(update_fields=["notified_at"])
        call_command("send_match_digests", stdout=StringIO())
        self.assertEqual(
            Notification.objects.filter(
                recipient=self.provider_admin,
                type=Notification.Type.REQUEST_MATCHED,
            ).count(),
            2,
        )

    def test_bid_received_accepted_and_rejected_notifications(self):
        service_request = self.create_request()
        bid = self.submit_bid(service_request)
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.client_user,
                type=Notification.Type.BID_RECEIVED,
                dedup_key=f"bid_received:{bid.id}",
            ).exists()
        )

        self.authenticate(self.client_user)
        response = self.client.post(reverse("bid-accept", args=[bid.id]))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.provider_admin,
                type=Notification.Type.BID_ACCEPTED,
                dedup_key=f"bid_accepted:{bid.id}",
            ).exists()
        )

        second_request = self.create_request()
        second_bid = self.submit_bid(second_request)
        self.authenticate(self.client_user)
        rejected = self.client.post(reverse("bid-reject", args=[second_bid.id]))
        self.assertEqual(rejected.status_code, status.HTTP_200_OK)
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.provider_admin,
                type=Notification.Type.BID_REJECTED,
                dedup_key=f"bid_rejected:{second_bid.id}",
            ).exists()
        )

    def test_request_edit_notifies_provider_bid_needs_review(self):
        service_request = self.create_request()
        bid = self.submit_bid(service_request)
        self.authenticate(self.client_user)
        response = self.client.patch(
            reverse("service-request-detail", args=[service_request.id]),
            {"title": "Updated title"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(Bid.objects.get(pk=bid.pk).status, Bid.Status.REQUIRES_REVIEW)
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.provider_admin,
                type=Notification.Type.BID_NEEDS_REVIEW,
                dedup_key=f"bid_needs_review:{bid.id}:v{service_request.version + 1}",
            ).exists()
        )

    def test_booking_lifecycle_events_notify_the_other_party(self):
        service_request = self.create_request()
        bid, booking = self.accept_bid(service_request)

        self.authenticate(self.client_user)
        paid = self.client.post(reverse("booking-pay", args=[booking.id]))
        self.assertEqual(paid.status_code, status.HTTP_200_OK)
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.provider_admin,
                type=Notification.Type.BOOKING_PAID,
                dedup_key=f"booking_paid:{booking.id}",
            ).exists()
        )

        proposed_start = (timezone.now() + timedelta(days=1)).isoformat()
        proposed = self.client.post(
            reverse("booking-schedule-proposals", args=[booking.id]),
            {"proposed_start": proposed_start},
            format="json",
        )
        self.assertEqual(proposed.status_code, status.HTTP_201_CREATED)
        proposal_id = proposed.data["id"]
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.provider_admin,
                type=Notification.Type.SCHEDULE_PROPOSED,
                dedup_key=f"schedule_proposed:{proposal_id}",
            ).exists()
        )

        self.authenticate(self.provider_admin)
        accepted = self.client.post(
            reverse("schedule-proposal-accept", args=[proposal_id])
        )
        self.assertEqual(accepted.status_code, status.HTTP_200_OK)
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.client_user,
                type=Notification.Type.SCHEDULE_ACCEPTED,
                dedup_key=f"schedule_accepted:{proposal_id}",
            ).exists()
        )

        now = timezone.now()
        duration = bid.estimated_duration or timedelta(hours=1)
        Booking.objects.filter(pk=booking.pk).update(
            start_datetime=now - duration - timedelta(minutes=5),
            end_datetime=now - timedelta(minutes=5),
        )
        call_command("process_booking_deadlines", stdout=StringIO())
        for recipient, suffix in (
            (self.client_user, "client"),
            (self.provider_admin, "provider"),
        ):
            self.assertTrue(
                Notification.objects.filter(
                    recipient=recipient,
                    type=Notification.Type.BOOKING_AWAITING_CONFIRMATION,
                    dedup_key=(
                        f"booking_awaiting_confirmation:{booking.id}:open:{suffix}"
                    ),
                ).exists()
            )

        self.authenticate(self.client_user)
        confirmed = self.client.post(
            reverse("booking-confirm-completion", args=[booking.id])
        )
        self.assertEqual(confirmed.status_code, status.HTTP_200_OK)
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.provider_admin,
                type=Notification.Type.BOOKING_COMPLETION_CONFIRMED,
                dedup_key=f"booking_completion_confirmed:{booking.id}",
            ).exists()
        )


class WarrantyResolutionNotificationTests(WarrantyTestBase):
    def test_resolution_notifies_both_parties(self):
        _, _, booking = self.create_accepted_booking(warranty_days=60)
        self.complete_booking(booking)
        claim_id = self.open_claim(booking).data["id"]

        self.authenticate(self.provider_admin)
        self.client.post(
            reverse("warranty-claim-respond", args=[claim_id]),
            {"provider_response": "We will inspect it."},
            format="json",
        )
        self.authenticate(self.client_user)
        resolve = self.client.post(
            reverse("warranty-claim-resolve", args=[claim_id]),
            {"resolution": "Fixed.", "status": "resolved"},
            format="json",
        )
        self.assertEqual(resolve.status_code, status.HTTP_200_OK)

        for recipient in (self.client_user, self.provider_admin):
            self.assertTrue(
                Notification.objects.filter(
                    recipient=recipient,
                    type=Notification.Type.WARRANTY_CLAIM_RESOLVED,
                ).exists()
            )
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.provider_admin,
                type=Notification.Type.WARRANTY_CLAIM_OPENED,
            ).exists()
        )
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.client_user,
                type=Notification.Type.WARRANTY_CLAIM_RESPONDED,
            ).exists()
        )


class ProcessNotificationsTests(ServiceRequestTestBase):
    def setUp(self):
        super().setUp()
        self.device = Device.objects.create(
            user=self.client_user,
            registration_id="push-token",
            id_type=Device.IdType.TOKEN,
            platform=Device.Platform.ANDROID,
        )
        self.notification = notify(
            self.client_user,
            Notification.Type.SYSTEM,
            dedup_key="process-me",
            title="Push me",
            body="Push body",
        )
        self.delivery = NotificationDelivery.objects.get(
            notification=self.notification
        )

    def test_process_sends_due_delivery_once(self):
        with patch(
            "api.services.notifications.send_push", return_value="message-id"
        ) as send_push:
            counts = process_notifications()

        self.assertEqual(counts[NotificationDelivery.Status.SENT], 1)
        self.assertEqual(send_push.call_count, 1)
        send_push.assert_called_once_with(self.device, self.notification)
        self.delivery.refresh_from_db()
        self.assertEqual(self.delivery.status, NotificationDelivery.Status.SENT)
        self.assertEqual(self.delivery.attempts, 1)
        self.assertIsNotNone(self.delivery.sent_at)
        self.assertEqual(self.delivery.last_error, "")

        with patch("api.services.notifications.send_push") as second_send:
            process_notifications()
        second_send.assert_not_called()

    def test_failure_backs_off_and_stops_after_max_attempts(self):
        with patch(
            "api.services.notifications.send_push",
            side_effect=RuntimeError("FCM unavailable"),
        ) as send_push:
            before = timezone.now()
            process_notifications()
            self.delivery.refresh_from_db()
            self.assertEqual(self.delivery.status, NotificationDelivery.Status.FAILED)
            self.assertEqual(self.delivery.attempts, 1)
            self.assertGreaterEqual(
                self.delivery.scheduled_for,
                before + timedelta(seconds=50),
            )
            self.assertIn("FCM unavailable", self.delivery.last_error)

            # Not due yet: another immediate run must not retry.
            process_notifications()
            self.assertEqual(send_push.call_count, 1)

            for _ in range(MAX_DELIVERY_ATTEMPTS - 1):
                NotificationDelivery.objects.filter(pk=self.delivery.pk).update(
                    scheduled_for=timezone.now() - timedelta(seconds=1)
                )
                process_notifications()

            # Make the max-attempt delivery due again: it must not be retried.
            NotificationDelivery.objects.filter(pk=self.delivery.pk).update(
                scheduled_for=timezone.now() - timedelta(seconds=1)
            )
            process_notifications()
            self.assertEqual(send_push.call_count, MAX_DELIVERY_ATTEMPTS)

        self.assertEqual(send_push.call_count, MAX_DELIVERY_ATTEMPTS)
        self.delivery.refresh_from_db()
        self.assertEqual(self.delivery.status, NotificationDelivery.Status.FAILED)
        self.assertEqual(self.delivery.attempts, MAX_DELIVERY_ATTEMPTS)
        self.assertIn("FCM unavailable", self.delivery.last_error)

    def test_unregistered_error_removes_device_and_ignores_delivery(self):
        with patch(
            "api.services.notifications.send_push",
            side_effect=fcm.UnregisteredError("token no longer valid"),
        ):
            process_notifications()

        self.assertFalse(Device.objects.filter(pk=self.device.pk).exists())
        self.delivery.refresh_from_db()
        self.assertEqual(self.delivery.status, NotificationDelivery.Status.IGNORED)
        self.assertIn("token no longer valid", self.delivery.last_error)

    def test_missing_device_and_disabled_push_are_ignored_without_sending(self):
        self.device.delete()
        with patch("api.services.notifications.send_push") as send_push:
            process_notifications()
        send_push.assert_not_called()
        self.delivery.refresh_from_db()
        self.assertEqual(self.delivery.status, NotificationDelivery.Status.IGNORED)
        self.assertIn("no registered devices", self.delivery.last_error)

        NotificationPreference.objects.create(
            user=self.client_user, push_enabled=False
        )
        NotificationDelivery.objects.filter(pk=self.delivery.pk).update(
            status=NotificationDelivery.Status.PENDING,
            attempts=0,
            last_error="",
            scheduled_for=timezone.now() - timedelta(seconds=1),
        )
        Device.objects.create(
            user=self.client_user,
            registration_id="token-again",
            id_type=Device.IdType.TOKEN,
            platform=Device.Platform.ANDROID,
        )
        with patch("api.services.notifications.send_push") as send_push:
            process_notifications()
        send_push.assert_not_called()
        self.delivery.refresh_from_db()
        self.assertEqual(self.delivery.status, NotificationDelivery.Status.IGNORED)
        self.assertIn("disabled", self.delivery.last_error)

    def test_http_response_is_unaffected_by_fcm_failure(self):
        ProviderSpecialty.objects.create(
            provider=self.provider, service=self.service
        )
        ProviderServiceArea.objects.create(
            provider=self.provider, city="Sao Paulo", state="SP"
        )
        self.authenticate(self.client_user)
        with patch(
            "api.services.notifications.send_push",
            side_effect=RuntimeError("FCM down"),
        ) as send_push:
            response = self.client.post(
                reverse("service-requests"),
                self.request_payload(),
                format="json",
            )
            send_push.assert_not_called()
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        delivery = NotificationDelivery.objects.get(
            notification__recipient=self.provider_admin,
            notification__type=Notification.Type.REQUEST_MATCHED,
        )
        self.assertEqual(delivery.status, NotificationDelivery.Status.PENDING)
