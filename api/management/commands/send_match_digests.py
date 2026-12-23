from django.core.management.base import BaseCommand

from api.services.notifications import send_match_summaries


class Command(BaseCommand):
    help = "Alias for send_match_summaries."

    def handle(self, *args, **options):
        count = send_match_summaries()
        self.stdout.write(
            self.style.SUCCESS(f"Sent {count} match summary notification(s).")
        )
