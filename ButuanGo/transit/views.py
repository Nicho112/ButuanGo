import logging
import math

from django.contrib.auth import authenticate
from django.db import transaction
from django.db.models import ProtectedError, Q
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.authtoken.models import Token
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.exceptions import ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle, ScopedRateThrottle
from rest_framework.views import exception_handler

from . import graph as graph_mod
from .geo import haversine_km
from .models import (AuditLog, BoardingStop, DatscoRoute, DestinationArea, FareMatrix, RouteStop, StaffAdmin)
from .permissions import StaffRolePermission
from .routing import plan_trip
from .serializers import (AuditSerializer, DestinationSerializer, FareSerializer, PlanRequestSerializer,
                          RouteSerializer, RouteStopsInSerializer, StaffSerializer, StopSerializer)

log = logging.getLogger(__name__)


def api_exception_handler(exc, context):
    resp = exception_handler(exc, context)
    if resp is not None and isinstance(resp.data, dict) and "detail" in resp.data:
        resp.data = {"detail": str(resp.data["detail"])}
    return resp


def audit(user, action, entity, target_id="", detail=""):
    AuditLog.objects.create(staff=user if getattr(user, "pk", None) else None,
                            staff_username=getattr(user, "username", ""), action_type=action,
                            target_entity=entity, target_id=str(target_id), detail=str(detail)[:255])


# ------------------------------------------------------------------ public API
def _route_payload(route, stops):
    pts = [[s.stop.latitude, s.stop.longitude] for s in stops]
    km = sum(haversine_km(a[0], a[1], b[0], b[1]) for a, b in zip(pts, pts[1:])) * 1.25
    return {
        "route_id": route.route_id, "code": route.route_code, "name": route.route_name, "operator": route.operator,
        "color": route.line_color_hex, "avg_speed_kmh": route.avg_speed_kmh, "is_verified": route.is_verified,
        "length_km": round(km, 1), "path": route.route_geom or pts,
        "stops": [{"stop_id": s.stop_id, "name": s.stop.stop_name, "type": s.stop.stop_type, "lat": s.stop.latitude,
                   "lng": s.stop.longitude, "sequence": s.stop_sequence, "direction": s.direction} for s in stops],
    }


@api_view(["GET"])
def health(request):
    return Response({"status": "ok"})


@api_view(["GET"])
def meta(request):
    routes = DatscoRoute.objects.filter(is_active=True)
    unverified = (routes.filter(is_verified=False).count() + BoardingStop.objects.filter(is_verified=False).count()
                  + FareMatrix.objects.filter(is_verified=False).count()
                  + DestinationArea.objects.filter(is_verified=False).count())
    return Response({
        "routes": routes.count(), "stops": BoardingStop.objects.count(),
        "destinations": DestinationArea.objects.count(), "fares": FareMatrix.objects.count(),
        "data_verified": unverified == 0 and routes.exists(),
        "categories": [c for c, _ in DestinationArea.CATEGORIES],
        "passenger_types": [c for c, _ in FareMatrix.CATEGORIES],
        "center": [8.9475, 125.5406],
    })


@api_view(["GET"])
def public_routes(request):
    out = []
    qs = DatscoRoute.objects.filter(is_active=True).prefetch_related("route_stops__stop")
    for r in qs:
        out.append(_route_payload(r, sorted(r.route_stops.all(), key=lambda s: s.stop_sequence)))
    return Response(out)


@api_view(["GET"])
def public_stops(request):
    used = set(RouteStop.objects.filter(route__is_active=True).values_list("stop_id", flat=True))
    stops = BoardingStop.objects.filter(pk__in=used)
    return Response([{"stop_id": s.stop_id, "name": s.stop_name, "type": s.stop_type, "barangay": s.barangay,
                      "lat": s.latitude, "lng": s.longitude, "is_verified": s.is_verified} for s in stops])


@api_view(["GET"])
def public_destinations(request):
    qs = DestinationArea.objects.select_related("nearest_stop")
    q = request.query_params.get("q", "").strip()
    cat = request.query_params.get("category", "").strip()
    if q:
        qs = qs.filter(Q(destination_name__icontains=q) | Q(municipality_city__icontains=q))
    if cat:
        qs = qs.filter(category=cat)
    return Response([{"destination_id": d.destination_id, "name": d.destination_name, "category": d.category,
                      "municipality_city": d.municipality_city, "lat": d.latitude, "lng": d.longitude,
                      "nearest_stop": d.nearest_stop.stop_name, "is_verified": d.is_verified} for d in qs])


@api_view(["GET"])
def nearby(request):
    try:
        lat, lng = float(request.query_params["lat"]), float(request.query_params["lng"])
        radius = float(request.query_params.get("radius_km", 1.5))
    except (KeyError, ValueError):
        raise ValidationError({"detail": "lat and lng are required numbers."})
    if not (math.isfinite(lat) and math.isfinite(lng) and -90 <= lat <= 90 and -180 <= lng <= 180):
        raise ValidationError({"detail": "lat/lng out of range."})
    radius = min(max(radius, 0.1), 10.0)
    g = graph_mod.get_graph()
    out = []
    for sid, s in g.stops.items():
        d = haversine_km(lat, lng, s["lat"], s["lng"])
        if d <= radius:
            routes = sorted({g.routes[n[0]]["code"] for n in g.stop_nodes[sid]})
            out.append({"stop_id": sid, "name": s["name"], "type": s["type"], "lat": s["lat"], "lng": s["lng"],
                        "distance_km": round(d, 2), "routes": routes})
    out.sort(key=lambda x: x["distance_km"])
    return Response(out[:10])


@api_view(["POST"])
@throttle_classes([ScopedRateThrottle])
def plan(request):
    ser = PlanRequestSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    d = ser.validated_data
    result = plan_trip(graph_mod.get_graph(), d["origin"], d["destination"], d["passenger_type"])
    return Response(result)


plan.cls.throttle_scope = "plan"


# ------------------------------------------------------------------ auth
class LoginThrottle(AnonRateThrottle):
    scope = "login"


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([LoginThrottle])
def login(request):
    username = str(request.data.get("username", "")).strip()
    password = request.data.get("password", "")
    user = authenticate(request, username=username, password=password) if username and isinstance(password, str) else None
    if user is None or not user.is_active:
        raise ValidationError({"detail": "Invalid username or password."})
    Token.objects.filter(user=user).delete()
    token = Token.objects.create(user=user)
    user.last_login = timezone.now()
    user.save(update_fields=["last_login"])
    audit(user, "Login", "Session", user.pk)
    return Response({"token": token.key, "user": _me(user)})


def _me(u):
    return {"id": u.pk, "username": u.username, "office_role": u.office_role, "role_label": u.get_office_role_display(),
            "can_edit": u.can_edit_data, "is_admin": u.office_role == StaffAdmin.ADMIN}


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def me(request):
    return Response(_me(request.user))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def logout(request):
    Token.objects.filter(user=request.user).delete()
    return Response(status=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ admin API
class Page(PageNumberPagination):
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 200


class AuditedViewSet(viewsets.ModelViewSet):
    permission_classes = [StaffRolePermission]
    entity = ""
    affects_graph = False
    pagination_class = None

    def _label(self, obj):
        return str(obj)

    def _after(self):
        if self.affects_graph:
            try:
                graph_mod.rebuild_and_persist()
            except Exception:  # snapshot failure must never block data entry
                log.exception("Graph snapshot failed")

    def perform_create(self, serializer):
        obj = serializer.save()
        audit(self.request.user, "Create", self.entity, obj.pk, self._label(obj))
        self._after()

    def perform_update(self, serializer):
        was_active = getattr(serializer.instance, "is_active", None)
        obj = serializer.save()
        action = "Archive" if was_active is True and getattr(obj, "is_active", True) is False else "Update"
        audit(self.request.user, action, self.entity, obj.pk, self._label(obj))
        self._after()

    def destroy(self, request, *args, **kwargs):
        obj = self.get_object()
        label, pk = self._label(obj), obj.pk
        try:
            obj.delete()
        except ProtectedError:
            return Response({"detail": "This record is still used by other records (routes, fares or destinations). "
                                       "Remove or reassign those first."}, status=status.HTTP_409_CONFLICT)
        audit(request.user, "Delete", self.entity, pk, label)
        self._after()
        return Response(status=status.HTTP_204_NO_CONTENT)


class StopViewSet(AuditedViewSet):
    serializer_class = StopSerializer
    entity = "Stops"
    affects_graph = True

    def get_queryset(self):
        qs = BoardingStop.objects.all()
        q = self.request.query_params.get("q", "").strip()
        return qs.filter(Q(stop_name__icontains=q) | Q(barangay__icontains=q)) if q else qs

    def _label(self, o):
        return o.stop_name


class DestinationViewSet(AuditedViewSet):
    serializer_class = DestinationSerializer
    entity = "Destinations"
    affects_graph = True

    def get_queryset(self):
        return DestinationArea.objects.select_related("nearest_stop")

    def _label(self, o):
        return o.destination_name


class RouteViewSet(AuditedViewSet):
    serializer_class = RouteSerializer
    queryset = DatscoRoute.objects.all()
    entity = "Routes"
    affects_graph = True

    def _label(self, o):
        return "%s %s" % (o.route_code, o.route_name)

    def get_serializer_context(self):
        return super().get_serializer_context()

    @staticmethod
    def _stops(route):
        return [{"stop_id": rs.stop_id, "name": rs.stop.stop_name, "direction": rs.direction, "sequence": rs.stop_sequence}
                for rs in route.route_stops.select_related("stop").order_by("stop_sequence")]

    def retrieve(self, request, *args, **kwargs):
        r = self.get_object()
        data = self.get_serializer(r).data
        data["stops"] = self._stops(r)
        return Response(data)

    from rest_framework.decorators import action as _action

    @_action(detail=True, methods=["get", "put"], url_path="stops")
    def stops(self, request, pk=None):
        route = self.get_object()
        if request.method == "GET":
            return Response(self._stops(route))
        ser = RouteStopsInSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        with transaction.atomic():
            route.route_stops.all().delete()
            RouteStop.objects.bulk_create([
                RouteStop(route=route, stop_id=sid, stop_sequence=i, direction=d)
                for i, (sid, d) in enumerate(ser.validated_data["stops"], start=1)])
            route.save(update_fields=["updated_at"])
        audit(request.user, "Update", "Routes", route.pk, "Stop sequence (%d stops)" % len(ser.validated_data["stops"]))
        self._after()
        return Response(self._stops(route))


class FareViewSet(AuditedViewSet):
    serializer_class = FareSerializer
    entity = "Fares"
    pagination_class = Page

    def get_queryset(self):
        qs = FareMatrix.objects.select_related("route", "boarding_stop", "alighting_stop")
        p = self.request.query_params
        if p.get("route"):
            qs = qs.filter(route_id=p["route"]) if p["route"].isdigit() else qs.none()
        if p.get("q", "").strip():
            q = p["q"].strip()
            qs = qs.filter(Q(boarding_stop__stop_name__icontains=q) | Q(alighting_stop__stop_name__icontains=q))
        return qs

    def _label(self, o):
        return "%s: %s -> %s %s" % (o.route.route_code, o.boarding_stop.stop_name, o.alighting_stop.stop_name,
                                    o.fare_amount_php)


class StaffViewSet(AuditedViewSet):
    serializer_class = StaffSerializer
    queryset = StaffAdmin.objects.all().order_by("username")
    entity = "Staff"
    read_roles = write_roles = ("ADMIN",)

    def _label(self, o):
        return "%s (%s)" % (o.username, o.office_role)

    def perform_update(self, serializer):
        inst = serializer.instance
        if inst.pk == self.request.user.pk and (serializer.validated_data.get("is_active") is False or
                                                serializer.validated_data.get("office_role", inst.office_role) != "ADMIN"):
            raise ValidationError({"detail": "You cannot deactivate or demote your own account."})
        super().perform_update(serializer)

    def destroy(self, request, *args, **kwargs):
        if self.get_object().pk == request.user.pk:
            return Response({"detail": "You cannot delete your own account."}, status=status.HTTP_400_BAD_REQUEST)
        return super().destroy(request, *args, **kwargs)


class AuditViewSet(viewsets.ReadOnlyModelViewSet):
    permission_classes = [StaffRolePermission]
    serializer_class = AuditSerializer
    pagination_class = Page

    def get_queryset(self):
        qs = AuditLog.objects.all()
        q = self.request.query_params.get("q", "").strip()
        return qs.filter(Q(staff_username__icontains=q) | Q(target_entity__icontains=q) | Q(detail__icontains=q)) if q else qs


@api_view(["GET"])
@permission_classes([StaffRolePermission])
def overview(request):
    g = graph_mod.get_graph()
    return Response({
        "routes": DatscoRoute.objects.filter(is_active=True).count(),
        "routes_archived": DatscoRoute.objects.filter(is_active=False).count(),
        "stops": BoardingStop.objects.count(), "fares": FareMatrix.objects.count(),
        "destinations": DestinationArea.objects.count(),
        "unverified": {"routes": DatscoRoute.objects.filter(is_verified=False).count(),
                       "stops": BoardingStop.objects.filter(is_verified=False).count(),
                       "fares": FareMatrix.objects.filter(is_verified=False).count(),
                       "destinations": DestinationArea.objects.filter(is_verified=False).count()},
        "graph": {"nodes": len(g.nodes), "edges": g.edge_count},
        "recent": AuditSerializer(AuditLog.objects.all()[:6], many=True).data,
    })


@api_view(["POST"])
@permission_classes([StaffRolePermission])
def rebuild(request):
    g = graph_mod.rebuild_and_persist()
    audit(request.user, "Rebuild", "Graph", "", "%d nodes, %d edges" % (len(g.nodes), g.edge_count))
    return Response({"nodes": len(g.nodes), "edges": g.edge_count})


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


@api_view(["POST"])
@permission_classes([StaffRolePermission])
def accuracy(request):
    """Objective 5: route-match rate and fare / travel-time MAE & RMSE over test trips."""
    trips = request.data.get("trips")
    if not isinstance(trips, list) or not trips or len(trips) > 200:
        raise ValidationError({"detail": "Provide 1-200 test trips."})
    g = graph_mod.get_graph()
    rows, fare_err, time_err, matches = [], [], [], 0
    for i, t in enumerate(trips, start=1):
        if not isinstance(t, dict):
            raise ValidationError({"detail": "Trip %d is invalid." % i})
        ser = PlanRequestSerializer(data={"origin": t.get("origin"), "destination": t.get("destination"),
                                          "passenger_type": t.get("passenger_type", "Regular")})
        if not ser.is_valid():
            raise ValidationError({"detail": "Trip %d: %s" % (i, ser.errors)})
        d = ser.validated_data
        res = plan_trip(g, d["origin"], d["destination"], d["passenger_type"])
        row = {"trip": i, "found": res["found"]}
        if res["found"]:
            got = res["summary"]["routes"]
            exp = [str(x).strip() for x in (t.get("expected_routes") or [])]
            row.update(system_routes=got, expected_routes=exp, system_fare=res["summary"]["fare_php"],
                       system_minutes=res["summary"]["total_minutes"])
            if exp:
                row["route_match"] = got == exp
                matches += row["route_match"]
            af, at = _num(t.get("actual_fare")), _num(t.get("actual_minutes"))
            if af is not None:
                fare_err.append(res["summary"]["fare_php"] - af)
            if at is not None:
                time_err.append(res["summary"]["total_minutes"] - at)
        rows.append(row)
    with_expected = sum(1 for r in rows if "route_match" in r)

    def stats(errs):
        if not errs:
            return None
        n = len(errs)
        return {"n": n, "mae": round(sum(abs(e) for e in errs) / n, 3), "rmse": round(math.sqrt(sum(e * e for e in errs) / n), 3)}
    return Response({"trips": rows, "route_match_rate": round(100 * matches / with_expected, 1) if with_expected else None,
                     "route_match_n": with_expected, "fare": stats(fare_err), "time": stats(time_err)})
