"""Builds the weighted DATSCO route graph G = (V, E) described in Chapter 1.

Nodes   : one per (route, stop) pair, so a rider is always "on" a specific route.
Edges   : Route Segment (consecutive stops on a route, weight = d / v_bar * 60),
          Transfer Link (same stop, different route, weight = transfer penalty) and
          Walking Link (different nearby stops on different routes, walk time + penalty).
"""
import threading
from dataclasses import dataclass
from decimal import Decimal

from django.conf import settings
from django.db import connection, transaction
from django.db.models import Count, Max

from .geo import haversine_km
from .models import (BoardingStop, DatscoRoute, DestinationArea, FareMatrix, GraphEdge, GraphNode, RouteStop)

SEGMENT, TRANSFER, WALK = "Route Segment", "Transfer Link", "Walking Link"


@dataclass
class Edge:
    to: tuple
    time: float
    transfer: bool
    kind: str
    route_id: int | None
    km: float
    path: list


class Graph:
    def __init__(self):
        self.adj = {}          # node -> [Edge]
        self.nodes = {}        # node -> dict(route_id, stop_id, lat, lng)
        self.stops = {}        # stop_id -> dict
        self.stop_nodes = {}   # stop_id -> [node]
        self.routes = {}       # route_id -> dict
        self.fares = {}        # (route, board, alight, category) -> dict(amount, verified)
        self.destinations = {}
        self.fingerprint = None

    @property
    def edge_count(self):
        return sum(len(v) for v in self.adj.values())


def _fingerprint():
    parts = []
    for model in (DatscoRoute, BoardingStop, RouteStop, DestinationArea, FareMatrix):
        agg = model.objects.aggregate(c=Count("pk"), m=Max("updated_at"))
        parts.append((agg["c"], agg["m"]))
    return tuple(parts)


def build_graph():
    cfg = settings.ROUTING
    g = Graph()
    g.fingerprint = _fingerprint()
    walk_speed = cfg["WALK_SPEED_KMH"]
    circ = cfg["CIRCUITY"]
    penalty = cfg["TRANSFER_PENALTY_MIN"]

    routes = DatscoRoute.objects.filter(is_active=True)
    rs_by_route = {}
    for rs in RouteStop.objects.filter(route__is_active=True).select_related("stop").order_by("route_id", "stop_sequence"):
        rs_by_route.setdefault(rs.route_id, []).append(rs)

    for r in routes:
        stops = rs_by_route.get(r.route_id, [])
        if len(stops) < 2:
            continue
        g.routes[r.route_id] = dict(id=r.route_id, code=r.route_code, name=r.route_name, color=r.line_color_hex,
                                    speed=r.avg_speed_kmh, verified=r.is_verified, operator=r.operator)
        for rs in stops:
            s = rs.stop
            node = (r.route_id, s.stop_id)
            g.nodes[node] = dict(route_id=r.route_id, stop_id=s.stop_id, lat=s.latitude, lng=s.longitude)
            g.adj.setdefault(node, [])
            g.stops[s.stop_id] = dict(id=s.stop_id, name=s.stop_name, type=s.stop_type, lat=s.latitude,
                                      lng=s.longitude, verified=s.is_verified, barangay=s.barangay)
            g.stop_nodes.setdefault(s.stop_id, [])
            if node not in g.stop_nodes[s.stop_id]:
                g.stop_nodes[s.stop_id].append(node)
        for a, b in zip(stops, stops[1:]):
            if a.stop_id == b.stop_id:
                continue
            km = haversine_km(a.stop.latitude, a.stop.longitude, b.stop.latitude, b.stop.longitude) * circ
            minutes = km / r.avg_speed_kmh * 60
            na, nb = (r.route_id, a.stop_id), (r.route_id, b.stop_id)
            pa = [[a.stop.latitude, a.stop.longitude], [b.stop.latitude, b.stop.longitude]]
            if a.direction in (RouteStop.BOTH, RouteStop.OUTBOUND) and b.direction in (RouteStop.BOTH, RouteStop.OUTBOUND):
                g.adj[na].append(Edge(nb, minutes, False, SEGMENT, r.route_id, km, pa))
            if a.direction in (RouteStop.BOTH, RouteStop.INBOUND) and b.direction in (RouteStop.BOTH, RouteStop.INBOUND):
                g.adj[nb].append(Edge(na, minutes, False, SEGMENT, r.route_id, km, pa[::-1]))

    # Transfer links: same physical stop, different route.
    for sid, nodes in g.stop_nodes.items():
        s = g.stops[sid]
        for u in nodes:
            for v in nodes:
                if u != v:
                    g.adj[u].append(Edge(v, penalty, True, TRANSFER, None, 0.0, [[s["lat"], s["lng"]]] * 2))
    # Walking links: nearby distinct stops, different routes.
    sids = list(g.stops)
    for i, sa in enumerate(sids):
        A = g.stops[sa]
        for sb in sids[i + 1:]:
            B = g.stops[sb]
            km = haversine_km(A["lat"], A["lng"], B["lat"], B["lng"]) * circ
            if km > cfg["WALK_LINK_KM"]:
                continue
            minutes = km / walk_speed * 60 + penalty
            path = [[A["lat"], A["lng"]], [B["lat"], B["lng"]]]
            for u in g.stop_nodes[sa]:
                for v in g.stop_nodes[sb]:
                    if u[0] != v[0]:
                        g.adj[u].append(Edge(v, minutes, True, WALK, None, km, path))
                        g.adj[v].append(Edge(u, minutes, True, WALK, None, km, path[::-1]))

    for f in FareMatrix.objects.all():
        g.fares[(f.route_id, f.boarding_stop_id, f.alighting_stop_id, f.passenger_category)] = dict(
            amount=f.fare_amount_php, verified=f.is_verified)
    for d in DestinationArea.objects.select_related("nearest_stop"):
        g.destinations[d.destination_id] = d
    return g


_cache = {"graph": None}
_lock = threading.Lock()


def invalidate():
    with _lock:
        _cache["graph"] = None


def get_graph():
    """Return the cached graph, rebuilding it if any source table changed (also across workers)."""
    with _lock:
        fp = _fingerprint()
        g = _cache["graph"]
        if g is None or g.fingerprint != fp:
            g = _cache["graph"] = build_graph()
        return g


def rebuild_and_persist():
    """Rebuild the in-memory graph and store a snapshot in graph_nodes / graph_edges."""
    invalidate()
    g = get_graph()
    persist_graph(g)
    return g


@transaction.atomic
def persist_graph(g):
    if connection.vendor == "postgresql":
        with connection.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(731001)")
    GraphEdge.objects.all().delete()
    GraphNode.objects.all().delete()
    ids, nodes = {}, []
    for i, (node, info) in enumerate(g.nodes.items(), start=1):
        ids[node] = i
        st = g.stops[info["stop_id"]]
        ntype = {"Terminal": "Terminal", "Transfer Point": "Transfer"}.get(st["type"], "Stop")
        nodes.append(GraphNode(node_id=i, stop_id=info["stop_id"], route_id=info["route_id"], node_type=ntype,
                               latitude=info["lat"], longitude=info["lng"]))
    next_id = len(nodes) + 1
    dest_ids = {}
    for did, d in g.destinations.items():
        if d.nearest_stop_id not in g.stop_nodes:
            continue
        dest_ids[did] = next_id
        nodes.append(GraphNode(node_id=next_id, destination_id=did, node_type="Destination",
                               latitude=d.latitude, longitude=d.longitude))
        next_id += 1
    GraphNode.objects.bulk_create(nodes, batch_size=500)
    edges, eid = [], 1
    for u, lst in g.adj.items():
        for e in lst:
            edges.append(GraphEdge(
                edge_id=eid, route_id=e.route_id, source_node_u_id=ids[u], target_node_v_id=ids[e.to],
                edge_type=e.kind, length_km=e.km, travel_time_min=e.time,
                transfer_penalty_min=e.time if e.kind == TRANSFER else (settings.ROUTING["TRANSFER_PENALTY_MIN"] if e.kind == WALK else 0),
                edge_geom=e.path))
            eid += 1
    cfg = settings.ROUTING
    for did, d in g.destinations.items():
        if did not in dest_ids:
            continue
        s = g.stops[d.nearest_stop_id]
        km = haversine_km(s["lat"], s["lng"], d.latitude, d.longitude) * cfg["CIRCUITY"]
        for u in g.stop_nodes[d.nearest_stop_id]:
            edges.append(GraphEdge(edge_id=eid, route_id=None, source_node_u_id=ids[u], target_node_v_id=dest_ids[did],
                                   edge_type=WALK, length_km=km, travel_time_min=km / cfg["WALK_SPEED_KMH"] * 60,
                                   transfer_penalty_min=0, edge_geom=[[s["lat"], s["lng"]], [d.latitude, d.longitude]]))
            eid += 1
    GraphEdge.objects.bulk_create(edges, batch_size=500)
