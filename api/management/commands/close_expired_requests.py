from django.core.management.base import BaseCommand

from api.models import ServiceRequest
from api.services.service_requests import expire_overdue_requests


class Command(BaseCommand):
    help = "Close service requests whose expiration date has passed."

    def handle(self, *args, **options):
        before = ServiceRequest.objects.filter(
            status=ServiceRequest.Status.OPEN
        ).count()
        expire_overdue_requests()
        after = ServiceRequest.objects.filter(
            status=ServiceRequest.Status.OPEN
        ).count()
        self.stdout.write(
            self.style.SUCCESS(
                f"Closed {before - after} expired service request(s)."
            )
        )
