from django.core.management.base import BaseCommand

from api.services.bookings import process_booking_deadlines


class Command(BaseCommand):
    help = (
        "Process booking deadlines: expire pending schedule proposals, cancel "
        "unpaid bookings, open confirmation windows and refund timed-out bookings."
    )

    def handle(self, *args, **options):
        processed = process_booking_deadlines()
        self.stdout.write(
            self.style.SUCCESS(
                f"Processed deadlines for {len(processed)} booking(s)."
            )
        )
