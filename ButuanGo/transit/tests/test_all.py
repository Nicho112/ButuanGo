from decimal import Decimal

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIClient

from transit import graph
from transit.geo import haversine_km
from transit.models import (AuditLog, BoardingStop, DatscoRoute, DestinationArea, FareMatrix, GraphEdge, GraphNode,
                            RouteStop, StaffAdmin)
from transit.routing import plan_trip


def mk_stop(name, lat, lng, t="Stop", ok=True):
    return BoardingStop.objects.create(stop_name=name, stop_type=t, latitude=lat, longitude=lng, is_verified=ok)


def mk_route(code, stops, speed=20, ok=True):
    r = DatscoRoute.objects.create(route_code=code, route_name=code, avg_speed_kmh=speed, is_verified=ok)
    for i, s in enumerate(stops, 1):
        RouteStop.objects.create(route=r, stop=s, stop_sequence=i)
    return r


class Base(TestCase):
    def setUp(self):
        cache.clear()
        graph.invalidate()
        # A(0) - B(1) - C(2) on route R1 ; C - D(3) - E(4) on route R2 (transfer at C), along a line of longitude.
        self.s = [mk_stop(n, 8.90 + i * 0.02, 125.50) for i, n in enumerate("ABCDE")]
        self.r1 = mk_route("R1", self.s[:3])
        self.r2 = mk_route("R2", self.s[2:])
        FareMatrix.objects.create(route=self.r1, boarding_stop=self.s[0], alighting_stop=self.s[2],
                                  fare_amount_php=Decimal("15.00"), is_verified=True)
        FareMatrix.objects.create(route=self.r2, boarding_stop=self.s[2], alighting_stop=self.s[4],
                                  fare_amount_php=Decimal("14.00"), is_verified=True)

    def pt(self, s, label=None):
        return {"lat": s.latitude, "lng": s.longitude, "label": label or s.stop_name}


class RoutingTests(Base):
    def test_transfer_route_found(self):
        res = plan_trip(graph.get_graph(), self.pt(self.s[0]), self.pt(self.s[4]))
        self.assertTrue(res["found"])
        self.assertEqual(res["summary"]["routes"], ["R1", "R2"])
        self.assertEqual(res["summary"]["transfers"], 1)
        self.assertEqual(res["summary"]["fare_php"], 29.0)
        self.assertTrue(res["data_verified"])

    def test_time_formula(self):
        res = plan_trip(graph.get_graph(), self.pt(self.s[0]), self.pt(self.s[2]))
        km = haversine_km(8.90, 125.5, 8.94, 125.5) * 1.25
        ride = [l for l in res["legs"] if l["type"] == "ride"][0]
        self.assertAlmostEqual(ride["minutes"], km / 20 * 60, delta=0.06)
        self.assertEqual(res["summary"]["transfers"], 0)

    def test_reverse_direction_and_midroute(self):
        res = plan_trip(graph.get_graph(), self.pt(self.s[4]), self.pt(self.s[1]))
        self.assertEqual(res["summary"]["routes"], ["R2", "R1"])

    def test_fewest_transfers_on_tie(self):
        from django.conf import settings
        from django.test import override_settings
        cfg = {**settings.ROUTING, "TRANSFER_PENALTY_MIN": 0.0}
        with override_settings(ROUTING=cfg):
            # R3 visits the same stops at the same speed: identical total time, but no transfer needed.
            mk_route("R3", self.s)
            res = plan_trip(graph.get_graph(), self.pt(self.s[0]), self.pt(self.s[4]))
        self.assertEqual(res["summary"]["transfers"], 0)
        self.assertEqual(res["summary"]["routes"], ["R3"])

    def test_walk_only_when_close(self):
        a = {"lat": 8.90, "lng": 125.50}
        b = {"lat": 8.9005, "lng": 125.5005}
        res = plan_trip(graph.get_graph(), a, b)
        self.assertEqual(res["mode"], "walk")
        self.assertEqual(res["summary"]["fare_php"], 0.0)

    def test_no_stop_nearby(self):
        res = plan_trip(graph.get_graph(), {"lat": 9.5, "lng": 126.5}, self.pt(self.s[4]))
        self.assertFalse(res["found"])
        self.assertEqual(res["code"], "no_origin_stop")

    def test_disconnected_network(self):
        x, y = mk_stop("X", 8.5, 125.0), mk_stop("Y", 8.52, 125.0)
        mk_route("R9", [x, y])
        res = plan_trip(graph.get_graph(), self.pt(self.s[0]), self.pt(x))
        self.assertFalse(res["found"])
        self.assertEqual(res["code"], "no_route")

    def test_walking_link_between_nearby_stops(self):
        # Stop F is ~100 m from C but only on route R4, so reaching it needs a walking link.
        f = mk_stop("F", self.s[2].latitude + 0.0008, 125.50)
        g = mk_stop("G", f.latitude + 0.04, 125.50)
        mk_route("R4", [f, g])
        res = plan_trip(graph.get_graph(), self.pt(self.s[0]), self.pt(g))
        self.assertTrue(res["found"])
        kinds = [l.get("kind") for l in res["legs"] if l["type"] == "transfer"]
        self.assertIn("Walking Link", kinds)

    def test_archived_route_ignored(self):
        self.r2.is_active = False
        self.r2.save()
        res = plan_trip(graph.get_graph(), self.pt(self.s[0]), self.pt(self.s[4]))
        self.assertFalse(res["found"])

    def test_one_way_direction(self):
        RouteStop.objects.filter(route=self.r1).update(direction="Outbound")
        RouteStop.objects.filter(route=self.r1).first().save()  # bump updated_at for cache fingerprint
        graph.invalidate()
        g = graph.get_graph()
        self.assertTrue(plan_trip(g, self.pt(self.s[0]), self.pt(self.s[2]))["found"])
        back = plan_trip(g, self.pt(self.s[2]), self.pt(self.s[0]))
        self.assertFalse(back["found"] and back["mode"] == "transit" and back["summary"]["routes"] == ["R1"])

    def test_cache_refreshes_after_edit(self):
        g1 = graph.get_graph()
        self.assertIs(g1, graph.get_graph())
        self.r1.avg_speed_kmh = 40
        self.r1.save()
        self.assertIsNot(g1, graph.get_graph())


class FareTests(Base):
    def test_matrix_discount_and_formula(self):
        g = graph.get_graph()
        r = plan_trip(g, self.pt(self.s[0]), self.pt(self.s[2]), "Student")
        self.assertEqual(r["summary"]["fare_php"], 12.0)
        self.assertEqual(r["fare_sources"], ["matrix_discount"])
        r = plan_trip(g, self.pt(self.s[0]), self.pt(self.s[1]))  # no matrix row -> formula, flagged unverified
        self.assertEqual(r["fare_sources"], ["formula"])
        self.assertFalse(r["data_verified"])
        self.assertEqual(r["summary"]["fare_php"], 13.0)

    def test_reverse_fare_lookup(self):
        r = plan_trip(graph.get_graph(), self.pt(self.s[2]), self.pt(self.s[0]))
        self.assertEqual(r["summary"]["fare_php"], 15.0)

    def test_explicit_category_row(self):
        FareMatrix.objects.create(route=self.r1, boarding_stop=self.s[0], alighting_stop=self.s[2],
                                  passenger_category="PWD", fare_amount_php=Decimal("11.50"))
        r = plan_trip(graph.get_graph(), self.pt(self.s[0]), self.pt(self.s[2]), "PWD")
        self.assertEqual(r["summary"]["fare_php"], 11.5)
        self.assertEqual(r["fare_sources"], ["matrix"])


class PublicApiTests(Base):
    def setUp(self):
        super().setUp()
        self.c = APIClient()
        self.dest = DestinationArea.objects.create(nearest_stop=self.s[4], destination_name="Place E", category="POI",
                                                   latitude=8.981, longitude=125.50)

    def test_endpoints(self):
        self.assertEqual(self.c.get("/api/health/").json(), {"status": "ok"})
        m = self.c.get("/api/meta/").json()
        self.assertEqual(m["routes"], 2)
        self.assertFalse(m["data_verified"])
        routes = self.c.get("/api/routes/").json()
        self.assertEqual([r["code"] for r in routes], ["R1", "R2"])
        self.assertEqual(len(routes[0]["stops"]), 3)
        self.assertEqual(len(self.c.get("/api/stops/").json()), 5)
        self.assertEqual(len(self.c.get("/api/destinations/?q=place").json()), 1)
        self.assertEqual(len(self.c.get("/api/destinations/?category=School").json()), 0)

    def test_plan_variants(self):
        body = {"origin": {"stop_id": self.s[0].pk}, "destination": {"destination_id": self.dest.pk}}
        r = self.c.post("/api/plan/", body, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["summary"]["routes"], ["R1", "R2"])
        r = self.c.post("/api/plan/", {"origin": {"lat": 8.9, "lng": 125.5}, "destination": {"lat": 8.98, "lng": 125.5},
                                       "passenger_type": "Senior"}, format="json")
        self.assertEqual(r.json()["passenger_type"], "Senior")

    def test_plan_validation(self):
        for bad in ({}, {"origin": {"lat": 200, "lng": 1}, "destination": {"lat": 1, "lng": 1}},
                    {"origin": {"stop_id": 99999}, "destination": {"lat": 1, "lng": 1}},
                    {"origin": {"lat": 8.9}, "destination": {"lat": 1, "lng": 1}},
                    {"origin": {"lat": 8.9, "lng": 125.5}, "destination": {"lat": 8.9, "lng": 125.5}, "passenger_type": "VIP"}):
            self.assertEqual(self.c.post("/api/plan/", bad, format="json").status_code, 400, bad)

    def test_nearby(self):
        r = self.c.get("/api/nearby/?lat=8.9&lng=125.5&radius_km=1").json()
        self.assertEqual(r[0]["name"], "A")
        self.assertEqual(r[0]["routes"], ["R1"])
        self.assertEqual(self.c.get("/api/nearby/?lat=abc&lng=1").status_code, 400)
        self.assertEqual(self.c.get("/api/nearby/?lat=95&lng=1").status_code, 400)

    def test_admin_requires_auth(self):
        for url in ("/api/admin/routes/", "/api/admin/stops/", "/api/admin/fares/", "/api/admin/staff/",
                    "/api/admin/audit-logs/", "/api/admin/overview/", "/api/auth/me/"):
            self.assertIn(self.c.get(url).status_code, (401, 403), url)
        self.assertIn(self.c.post("/api/admin/graph/rebuild/").status_code, (401, 403))

    def test_bad_token(self):
        self.c.credentials(HTTP_AUTHORIZATION="Token nope")
        self.assertEqual(self.c.get("/api/admin/routes/").status_code, 401)


class AdminApiTests(Base):
    def setUp(self):
        super().setUp()
        self.admin = StaffAdmin.objects.create_user("boss", password="Str0ng-pass-123", office_role="ADMIN")
        self.datsco = StaffAdmin.objects.create_user("dat", password="Str0ng-pass-123", office_role="DATSCO")
        self.cttmd = StaffAdmin.objects.create_user("ctt", password="Str0ng-pass-123", office_role="CTTMD")

    def login_as(self, user):
        c = APIClient()
        r = c.post("/api/auth/login/", {"username": user.username, "password": "Str0ng-pass-123"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        c.credentials(HTTP_AUTHORIZATION="Token " + r.json()["token"])
        return c

    def test_login(self):
        c = APIClient()
        self.assertEqual(c.post("/api/auth/login/", {"username": "boss", "password": "bad"}, format="json").status_code, 400)
        self.assertEqual(c.post("/api/auth/login/", {}, format="json").status_code, 400)
        a = self.login_as(self.admin)
        me = a.get("/api/auth/me/").json()
        self.assertEqual(me["office_role"], "ADMIN")
        self.assertTrue(AuditLog.objects.filter(action_type="Login").exists())
        self.assertEqual(a.post("/api/auth/logout/").status_code, 204)
        self.assertEqual(a.get("/api/auth/me/").status_code, 401)

    def test_inactive_user_cannot_login(self):
        self.cttmd.is_active = False
        self.cttmd.save()
        r = APIClient().post("/api/auth/login/", {"username": "ctt", "password": "Str0ng-pass-123"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_password_is_hashed(self):
        self.assertTrue(self.admin.password.startswith("pbkdf2_"))

    def test_role_permissions(self):
        ro = self.login_as(self.cttmd)
        self.assertEqual(ro.get("/api/admin/routes/").status_code, 200)
        self.assertEqual(ro.post("/api/admin/stops/", {"stop_name": "Z", "latitude": 8, "longitude": 125}, format="json").status_code, 403)
        self.assertEqual(ro.get("/api/admin/staff/").status_code, 403)
        self.assertEqual(ro.get("/api/admin/audit-logs/").status_code, 200)
        dat = self.login_as(self.datsco)
        self.assertEqual(dat.post("/api/admin/stops/", {"stop_name": "Z", "latitude": 8, "longitude": 125}, format="json").status_code, 201)
        self.assertEqual(dat.get("/api/admin/staff/").status_code, 403)
        self.assertEqual(self.login_as(self.admin).get("/api/admin/staff/").status_code, 200)

    def test_stop_crud_audit_and_graph_snapshot(self):
        a = self.login_as(self.admin)
        r = a.post("/api/admin/stops/", {"stop_name": "  New Stop ", "stop_type": "Stop", "latitude": 8.95, "longitude": 125.51}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        sid = r.json()["stop_id"]
        self.assertEqual(r.json()["stop_name"], "New Stop")
        self.assertEqual(a.patch("/api/admin/stops/%d/" % sid, {"is_verified": True}, format="json").status_code, 200)
        self.assertEqual(a.delete("/api/admin/stops/%d/" % sid).status_code, 204)
        acts = list(AuditLog.objects.filter(target_entity="Stops").values_list("action_type", flat=True))
        self.assertEqual(sorted(acts), ["Create", "Delete", "Update"])
        self.assertTrue(GraphNode.objects.count() > 0 and GraphEdge.objects.count() > 0)
        bad = a.post("/api/admin/stops/", {"stop_name": "X", "latitude": 99, "longitude": 125}, format="json")
        self.assertEqual(bad.status_code, 400)

    def test_delete_used_stop_blocked(self):
        a = self.login_as(self.admin)
        r = a.delete("/api/admin/stops/%d/" % self.s[0].pk)
        self.assertEqual(r.status_code, 409)
        self.assertIn("detail", r.json())

    def test_route_crud_and_stop_sequence(self):
        a = self.login_as(self.admin)
        r = a.post("/api/admin/routes/", {"route_code": "R7", "route_name": "Seven", "avg_speed_kmh": 25,
                                          "line_color_hex": "#112233"}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        rid = r.json()["route_id"]
        ok = a.put("/api/admin/routes/%d/stops/" % rid, {"stops": [{"stop_id": self.s[0].pk}, {"stop_id": self.s[3].pk}]}, format="json")
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertEqual([x["sequence"] for x in ok.json()], [1, 2])
        for bad in ([{"stop_id": self.s[0].pk}, {"stop_id": self.s[0].pk}], [{"stop_id": 9999}], [{"stop_id": "x"}],
                    [{"stop_id": self.s[0].pk, "direction": "Up"}]):
            self.assertEqual(a.put("/api/admin/routes/%d/stops/" % rid, {"stops": bad}, format="json").status_code, 400)
        res = plan_trip(graph.get_graph(), self.pt(self.s[0]), self.pt(self.s[3]))
        self.assertIn("R7", res["summary"]["routes"])  # snapshot/cache updated after the edit
        self.assertEqual(a.post("/api/admin/routes/", {"route_code": "R7", "route_name": "dup"}, format="json").status_code, 400)
        self.assertEqual(a.post("/api/admin/routes/", {"route_code": "R8", "route_name": "x", "line_color_hex": "red"}, format="json").status_code, 400)
        self.assertEqual(a.post("/api/admin/routes/", {"route_code": "R8", "route_name": "x", "avg_speed_kmh": 0}, format="json").status_code, 400)
        a.patch("/api/admin/routes/%d/" % rid, {"is_active": False}, format="json")
        self.assertTrue(AuditLog.objects.filter(action_type="Archive").exists())
        self.assertEqual(a.get("/api/admin/routes/%d/" % rid).json()["stops"][0]["name"], "A")

    def test_fare_validation(self):
        a = self.login_as(self.admin)
        base = {"route": self.r1.pk, "boarding_stop": self.s[0].pk, "alighting_stop": self.s[1].pk, "fare_amount_php": "13.00"}
        self.assertEqual(a.post("/api/admin/fares/", base, format="json").status_code, 201)
        self.assertEqual(a.post("/api/admin/fares/", base, format="json").status_code, 400)  # duplicate
        self.assertEqual(a.post("/api/admin/fares/", {**base, "alighting_stop": self.s[0].pk}, format="json").status_code, 400)
        self.assertEqual(a.post("/api/admin/fares/", {**base, "alighting_stop": self.s[4].pk}, format="json").status_code, 400)  # not on route
        self.assertEqual(a.post("/api/admin/fares/", {**base, "passenger_category": "Student", "fare_amount_php": "-1"}, format="json").status_code, 400)
        page = a.get("/api/admin/fares/?route=%d" % self.r1.pk).json()
        self.assertEqual(page["count"], 2)
        self.assertEqual(a.get("/api/admin/fares/?route=abc").json()["count"], 0)

    def test_staff_management(self):
        a = self.login_as(self.admin)
        r = a.post("/api/admin/staff/", {"username": "new1", "office_role": "DATSCO", "password": "Another-Str0ng-1"}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertNotIn("password", r.json())
        self.assertEqual(a.post("/api/admin/staff/", {"username": "new2", "office_role": "DATSCO", "password": "123"}, format="json").status_code, 400)
        self.assertEqual(a.post("/api/admin/staff/", {"username": "new3", "office_role": "DATSCO"}, format="json").status_code, 400)
        self.assertEqual(a.patch("/api/admin/staff/%d/" % self.admin.pk, {"is_active": False}, format="json").status_code, 400)
        self.assertEqual(a.delete("/api/admin/staff/%d/" % self.admin.pk).status_code, 400)
        uid = r.json()["id"]
        self.assertEqual(a.patch("/api/admin/staff/%d/" % uid, {"password": "Changed-Str0ng-9"}, format="json").status_code, 200)
        self.assertTrue(StaffAdmin.objects.get(pk=uid).check_password("Changed-Str0ng-9"))

    def test_overview_rebuild_accuracy(self):
        a = self.login_as(self.datsco)
        ov = a.get("/api/admin/overview/").json()
        self.assertEqual(ov["routes"], 2)
        self.assertGreater(ov["graph"]["nodes"], 0)
        rb = a.post("/api/admin/graph/rebuild/").json()
        self.assertEqual(rb["nodes"], 6)
        trips = [
            {"origin": self.pt(self.s[0]), "destination": self.pt(self.s[4]), "expected_routes": ["R1", "R2"], "actual_fare": 30, "actual_minutes": 20},
            {"origin": self.pt(self.s[0]), "destination": self.pt(self.s[2]), "expected_routes": ["R2"], "actual_fare": 15},
        ]
        r = a.post("/api/admin/accuracy/", {"trips": trips}, format="json").json()
        self.assertEqual(r["route_match_rate"], 50.0)
        self.assertEqual(r["fare"]["n"], 2)
        self.assertAlmostEqual(r["fare"]["mae"], 0.5)
        self.assertEqual(a.post("/api/admin/accuracy/", {"trips": []}, format="json").status_code, 400)
        self.assertEqual(self.login_as(self.cttmd).post("/api/admin/graph/rebuild/").status_code, 403)


class SeedTests(TestCase):
    def setUp(self):
        cache.clear()
        graph.invalidate()

    def test_seed_and_plan_every_destination_pair(self):
        call_command("seed_sample", verbosity=0)
        g = graph.get_graph()
        self.assertEqual(len(g.routes), 6)
        dests = list(DestinationArea.objects.all())
        self.assertGreater(GraphNode.objects.filter(node_type="Destination").count(), 0)
        for a in dests:
            for b in dests:
                if a.pk == b.pk:
                    continue
                res = plan_trip(g, dict(lat=a.latitude, lng=a.longitude, label=a.destination_name, stop_id=a.nearest_stop_id),
                                dict(lat=b.latitude, lng=b.longitude, label=b.destination_name, stop_id=b.nearest_stop_id))
                self.assertTrue(res["found"], (a, b, res))
                self.assertFalse(res["data_verified"])
        with self.assertRaises(Exception):
            call_command("seed_sample", verbosity=0)
