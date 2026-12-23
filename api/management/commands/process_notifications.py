from django.core.management.base import BaseCommand

from api.services.notifications import process_notifications


class Command(BaseCommand):
    help = "Process pending push notification deliveries."

    def add_arguments(self, parser):
        parser.add_argument(
            "--batch-size",
            type=int,
            default=100,
            help="Maximum number of deliveries to claim per batch.",
        )

    def handle(self, *args, **options):
        batch_size = max(1, options["batch_size"])
        counts = process_notifications(batch_size=batch_size)
        self.stdout.write(
            self.style.SUCCESS(
                "Processed notifications: "
                f"{counts['sent']} sent, "
                f"{counts['failed']} failed, "
                f"{counts['ignored']} ignored."
            )
        )
