from django.core.management.base import BaseCommand

from transit import graph


class Command(BaseCommand):
    help = "Rebuild the routing graph and store the snapshot in graph_nodes / graph_edges."

    def handle(self, *args, **opts):
        g = graph.rebuild_and_persist()
        self.stdout.write(self.style.SUCCESS("%d nodes, %d edges" % (len(g.nodes), g.edge_count)))
