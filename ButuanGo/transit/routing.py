"""Dijkstra route finder over the DATSCO graph (Dijkstra, 1959).

Cost is the pair (minutes, transfers) compared lexicographically, so when two routes
take the same time the one with fewer transfers wins (Chapter 1, p. 11).
"""
import heapq
import itertools
import math

from django.conf import settings

from .fares import leg_fare
from .geo import haversine_km
from .graph import SEGMENT

TARGET = ("__target__", 0)
INF = (math.inf, math.inf)


def _walk_min(km):
    return km / settings.ROUTING["WALK_SPEED_KMH"] * 60


def _candidates(g, lat, lng, force_stop=None):
    cfg = settings.ROUTING
    items = sorted((haversine_km(lat, lng, s["lat"], s["lng"]) * cfg["CIRCUITY"], sid) for sid, s in g.stops.items())
    chosen = [x for x in items if x[0] <= cfg["MAX_WALK_KM"]][: cfg["MAX_CANDIDATES"]]
    if force_stop in g.stops and force_stop not in {sid for _, sid in chosen}:
        s = g.stops[force_stop]
        chosen.append((haversine_km(lat, lng, s["lat"], s["lng"]) * cfg["CIRCUITY"], force_stop))
    return chosen


def _fail(code, message):
    return {"found": False, "code": code, "message": message}


def _point(p):
    return {"lat": p["lat"], "lng": p["lng"], "label": p.get("label") or "Selected point"}


def plan_trip(g, origin, dest, category="Regular"):
    """origin/dest: dict(lat, lng, label, stop_id?) -> result dict (see API docs)."""
    cfg = settings.ROUTING
    if not g.routes:
        return _fail("no_network", "No active DATSCO routes with at least two stops are available yet.")
    straight = haversine_km(origin["lat"], origin["lng"], dest["lat"], dest["lng"]) * cfg["CIRCUITY"]
    if straight <= cfg["WALK_ONLY_KM"]:
        return _walk_only(origin, dest, straight, category)

    oc = _candidates(g, origin["lat"], origin["lng"], origin.get("stop_id"))
    dc = _candidates(g, dest["lat"], dest["lng"], dest.get("stop_id"))
    if not oc:
        return _fail("no_origin_stop", "No DATSCO boarding point within %.1f km of the origin." % cfg["MAX_WALK_KM"])
    if not dc:
        return _fail("no_destination_stop", "No DATSCO stop within %.1f km of the destination." % cfg["MAX_WALK_KM"])

    best, parent, counter, heap = {}, {}, itertools.count(), []
    for km, sid in oc:
        for node in g.stop_nodes[sid]:
            cost = (_walk_min(km), 0)
            if cost < best.get(node, INF):
                best[node] = cost
                parent[node] = (None, ("start", sid, km))
                heapq.heappush(heap, (cost[0], 0, next(counter), node))
    targets = {}
    for km, sid in dc:
        for node in g.stop_nodes[sid]:
            targets[node] = (km, sid)

    while heap:
        t, tr, _, u = heapq.heappop(heap)
        if (t, tr) > best.get(u, INF):
            continue
        if u == TARGET:
            break
        if u in targets:
            km, sid = targets[u]
            cand = (t + _walk_min(km), tr)
            if cand < best.get(TARGET, INF):
                best[TARGET] = cand
                parent[TARGET] = (u, ("end", sid, km))
                heapq.heappush(heap, (cand[0], cand[1], next(counter), TARGET))
        for e in g.adj.get(u, ()):
            cand = (round(t + e.time, 9), tr + (1 if e.transfer else 0))
            if cand < best.get(e.to, INF):
                best[e.to] = cand
                parent[e.to] = (u, e)
                heapq.heappush(heap, (cand[0], cand[1], next(counter), e.to))

    if TARGET not in best:
        return _fail("no_route", "No DATSCO route connects these two places in the current network.")

    # Reconstruct node/edge path.
    end_info = parent[TARGET][1]
    node = parent[TARGET][0]
    edges, nodes = [], [node]
    while parent[node][0] is not None:
        prev, e = parent[node]
        edges.append(e)
        node = prev
        nodes.append(node)
    nodes.reverse()
    edges.reverse()
    start_info = parent[node][1]
    return _compose(g, origin, dest, category, start_info, end_info, nodes, edges)


def _stop_ref(g, sid):
    s = g.stops[sid]
    return {"stop_id": sid, "name": s["name"], "lat": s["lat"], "lng": s["lng"], "type": s["type"]}


def _compose(g, origin, dest, category, start_info, end_info, nodes, edges):
    legs = [{"type": "walk", "from": origin.get("label") or "Your location", "to": g.stops[start_info[1]]["name"],
             "km": round(start_info[2], 2), "minutes": round(_walk_min(start_info[2]), 1),
             "path": [[origin["lat"], origin["lng"]], [g.stops[start_info[1]]["lat"], g.stops[start_info[1]]["lng"]]]}]
    cur = None
    for (u, v), e in zip(zip(nodes, nodes[1:]), edges):
        if e.kind == SEGMENT:
            if cur is None or cur["route_id"] != e.route_id:
                cur = {"type": "ride", "route_id": e.route_id, "board": _stop_ref(g, u[1]), "stops": [_stop_ref(g, u[1])],
                       "km": 0.0, "minutes": 0.0, "path": [[g.stops[u[1]]["lat"], g.stops[u[1]]["lng"]]]}
                legs.append(cur)
            cur["stops"].append(_stop_ref(g, v[1]))
            cur["km"] += e.km
            cur["minutes"] += e.time
            cur["path"].append(e.path[-1])
        else:
            cur = None
            legs.append({"type": "transfer", "kind": e.kind, "from": g.stops[u[1]]["name"], "to": g.stops[v[1]]["name"],
                         "same_stop": u[1] == v[1], "km": round(e.km, 2), "minutes": round(e.time, 1), "path": e.path,
                         "to_route": g.routes[v[0]]["code"], "from_route": g.routes[u[0]]["code"]})
    if not any(l["type"] == "ride" for l in legs):
        return _walk_only(origin, dest, haversine_km(origin["lat"], origin["lng"], dest["lat"], dest["lng"])
                          * settings.ROUTING["CIRCUITY"], category)
    last = g.stops[end_info[1]]
    legs.append({"type": "walk", "from": last["name"], "to": dest.get("label") or "Destination",
                 "km": round(end_info[2], 2), "minutes": round(_walk_min(end_info[2]), 1),
                 "path": [[last["lat"], last["lng"]], [dest["lat"], dest["lng"]]]})

    fare_total, verified, sources = 0, True, set()
    for l in legs:
        if l["type"] != "ride":
            continue
        r = g.routes[l["route_id"]]
        amount, src, ok = leg_fare(g, l["route_id"], l["board"]["stop_id"], l["stops"][-1]["stop_id"], category, l["km"])
        l.update(route_code=r["code"], route_name=r["name"], color=r["color"], alight=l["stops"][-1],
                 stop_count=len(l["stops"]) - 1, km=round(l["km"], 2), minutes=round(l["minutes"], 1),
                 fare_php=float(amount), fare_source=src)
        fare_total += amount
        sources.add(src)
        verified = verified and ok and r["verified"]
        for sref in l["stops"]:
            verified = verified and g.stops[sref["stop_id"]]["verified"]
    total_min = sum(l["minutes"] for l in legs)
    return {
        "found": True, "mode": "transit", "passenger_type": category,
        "origin": _point(origin), "destination": _point(dest), "legs": legs,
        "summary": {
            "total_minutes": round(total_min, 1), "minutes": max(1, round(total_min)),
            "fare_php": float(fare_total),
            "ride_km": round(sum(l["km"] for l in legs if l["type"] == "ride"), 2),
            "walk_km": round(sum(l["km"] for l in legs if l["type"] in ("walk", "transfer")), 2),
            "transfers": sum(1 for l in legs if l["type"] == "transfer"),
            "routes": [l["route_code"] for l in legs if l["type"] == "ride"],
        },
        "fare_sources": sorted(sources), "data_verified": bool(verified),
    }


def _walk_only(origin, dest, km, category):
    minutes = _walk_min(km)
    return {
        "found": True, "mode": "walk", "passenger_type": category,
        "origin": _point(origin), "destination": _point(dest),
        "legs": [{"type": "walk", "from": origin.get("label") or "Your location", "to": dest.get("label") or "Destination",
                  "km": round(km, 2), "minutes": round(minutes, 1),
                  "path": [[origin["lat"], origin["lng"]], [dest["lat"], dest["lng"]]]}],
        "summary": {"total_minutes": round(minutes, 1), "minutes": max(1, round(minutes)), "fare_php": 0.0,
                    "ride_km": 0.0, "walk_km": round(km, 2), "transfers": 0, "routes": []},
        "fare_sources": [], "data_verified": True,
    }
