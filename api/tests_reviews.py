from datetime import timedelta

from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from .models import (
    Bid,
    Booking,
    Provider,
    Review,
    ReviewHistory,
    ServiceRequest,
)
from .tests import ServiceRequestTestBase


class ReviewTestBase(ServiceRequestTestBase):
    def fulfilled_request(self, mark_request_completed=True):
        service_request = self.create_request()
        bid = self.submit_bid(service_request)
        self.authenticate(self.client_user)
        accept = self.client.post(reverse("bid-accept", args=[bid.id]))
        self.assertEqual(accept.status_code, status.HTTP_200_OK)
        booking = Booking.objects.get(bid=bid)
        booking.status = Booking.Status.COMPLETED
        booking.save(update_fields=["status"])
        if mark_request_completed:
            service_request.status = ServiceRequest.Status.COMPLETED
            service_request.save(update_fields=["status"])
        else:
            service_request.status = ServiceRequest.Status.AWARDED
            service_request.save(update_fields=["status"])
        return service_request

    def review_url(self, service_request):
        return reverse("service-request-review", args=[service_request.id])

    def create_review(self, service_request, **overrides):
        payload = {"rating": 5, "comment": "Excellent work."}
        payload.update(overrides)
        return self.client.post(
            self.review_url(service_request), payload, format="json"
        )


class ReviewCreationTests(ReviewTestBase):
    def test_client_creates_review_for_fulfilled_request(self):
        service_request = self.fulfilled_request()

        response = self.create_review(service_request)

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["rating"], 5)
        self.assertEqual(response.data["comment"], "Excellent work.")
        self.assertEqual(response.data["provider"], self.provider.id)
        self.assertFalse(response.data["is_edited"])
        review = Review.objects.get(service_request=service_request)
        self.assertEqual(review.client, self.client_user)
        self.assertEqual(review.provider, self.provider)
        self.assertTrue(
            ReviewHistory.objects.filter(
                review=review, action=ReviewHistory.Action.CREATED
            ).exists()
        )

    def test_duplicate_review_rejected(self):
        service_request = self.fulfilled_request()
        self.create_review(service_request)

        response = self.create_review(service_request, rating=4)

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(Review.objects.count(), 1)

    def test_other_user_cannot_create_review(self):
        service_request = self.fulfilled_request()
        self.authenticate(self.other_client)

        response = self.create_review(service_request)

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(Review.objects.count(), 0)

    def test_unfulfilled_request_cannot_be_reviewed(self):
        service_request = self.fulfilled_request(mark_request_completed=False)
        booking = Booking.objects.get(service_request=service_request)
        booking.status = Booking.Status.SCHEDULED
        booking.save(update_fields=["status"])

        response = self.create_review(service_request)

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

    def test_completed_booking_allows_review_even_if_request_status_awarded(self):
        service_request = self.fulfilled_request(mark_request_completed=False)

        response = self.create_review(service_request)

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_invalid_rating_and_long_comment_rejected(self):
        service_request = self.fulfilled_request()

        for rating in (0, 6, "abc"):
            response = self.create_review(service_request, rating=rating)
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertIn("rating", response.data)

        response = self.create_review(service_request, comment="x" * 2001)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("comment", response.data)
        self.assertEqual(Review.objects.count(), 0)


class ProviderReviewAndRatingTests(ReviewTestBase):
    def test_provider_profile_exposes_average_and_count(self):
        first = self.fulfilled_request()
        self.create_review(first, rating=5)
        second = self.fulfilled_request()
        self.create_review(second, rating=3)

        response = self.client.get(reverse("provider-detail", args=[self.provider.id]))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["review_count"], 2)
        self.assertAlmostEqual(response.data["average_rating"], 4.0)

    def test_provider_reviews_paginated_newest_first(self):
        now = timezone.now()
        for index in range(3):
            service_request = self.fulfilled_request()
            review = Review.objects.create(
                client=self.client_user,
                service_request=service_request,
                provider=self.provider,
                rating=index + 1,
            )
            Review.objects.filter(pk=review.pk).update(
                created_at=now - timedelta(days=index)
            )

        self.authenticate(None)
        response = self.client.get(
            reverse("provider-reviews", args=[self.provider.id]),
            {"page_size": 2, "page": 1},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 3)
        self.assertEqual(len(response.data["results"]), 2)
        self.assertEqual(response.data["results"][0]["rating"], 1)
        self.assertEqual(response.data["results"][1]["rating"], 2)

        page_two = self.client.get(
            reverse("provider-reviews", args=[self.provider.id]),
            {"page_size": 2, "page": 2},
        )
        self.assertEqual(len(page_two.data["results"]), 1)


class ReviewEditDeleteTests(ReviewTestBase):
    def test_client_edits_review_marks_modified_and_records_date(self):
        service_request = self.fulfilled_request()
        created = self.create_review(service_request)
        review_id = created.data["id"]

        response = self.client.patch(
            self.review_url(service_request),
            {"rating": 2, "comment": "Changed my mind."},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["rating"], 2)
        self.assertEqual(response.data["comment"], "Changed my mind.")
        self.assertTrue(response.data["is_edited"])
        self.assertTrue(response.data["edited"])
        self.assertIsNotNone(response.data["updated_at"])
        self.assertIsNotNone(response.data["edited_at"])
        review = Review.objects.get(pk=review_id)
        self.assertTrue(review.is_edited)
        self.assertIsNotNone(review.updated_at)
        self.assertTrue(
            ReviewHistory.objects.filter(
                review=review, action=ReviewHistory.Action.UPDATED
            ).exists()
        )

    def test_other_user_cannot_edit_or_delete_review(self):
        service_request = self.fulfilled_request()
        created = self.create_review(service_request)
        review_id = created.data["id"]
        self.authenticate(self.other_client)

        edit = self.client.patch(
            self.review_url(service_request), {"rating": 1}, format="json"
        )
        delete = self.client.delete(self.review_url(service_request))
        review_by_id = self.client.delete(reverse("review-detail", args=[review_id]))

        self.assertEqual(edit.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(delete.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(review_by_id.status_code, status.HTTP_403_FORBIDDEN)
        self.assertTrue(Review.objects.filter(pk=review_id).exists())

    def test_client_deletes_review_and_aggregates_update(self):
        service_request = self.fulfilled_request()
        created = self.create_review(service_request)
        review_id = created.data["id"]

        response = self.client.delete(reverse("review-detail", args=[review_id]))

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Review.objects.filter(pk=review_id).exists())
        provider_response = self.client.get(
            reverse("provider-detail", args=[self.provider.id])
        )
        self.assertEqual(provider_response.data["review_count"], 0)

    def test_history_is_exposed(self):
        service_request = self.fulfilled_request()
        self.create_review(service_request)

        response = self.client.get(
            reverse("service-request-review-history", args=[service_request.id])
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["action"], "created")
