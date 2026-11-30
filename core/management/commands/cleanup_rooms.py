from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import RaceSession


class Command(BaseCommand):
    help = 'Delete race rooms (and their racers) older than --hours. Saved results are kept.'

    def add_arguments(self, parser):
        parser.add_argument('--hours', type=int, default=24, help='Delete rooms created more than this many hours ago.')

    def handle(self, *args, hours, **options):
        old_rooms = RaceSession.objects.filter(created_at__lt=timezone.now() - timedelta(hours=hours))
        count = old_rooms.count()
        old_rooms.delete()
        self.stdout.write(self.style.SUCCESS(f'Deleted {count} room(s) older than {hours} hours.'))
