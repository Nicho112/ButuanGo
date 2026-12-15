from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from transit import graph
from transit.models import DatscoRoute
from transit.seed_data import load_sample


class Command(BaseCommand):
    help = "Load the UNVERIFIED sample network (demo only). Refuses to run if routes already exist."

    def handle(self, *args, **opts):
        if DatscoRoute.objects.exists():
            raise CommandError("Routes already exist; refusing to add sample data.")
        with transaction.atomic():
            load_sample()
        g = graph.rebuild_and_persist()
        self.stdout.write(self.style.SUCCESS("Sample network loaded: %d graph nodes, %d edges." % (len(g.nodes), g.edge_count)))
