from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from .models import (AuditLog, BoardingStop, DatscoRoute, DestinationArea, FareMatrix, RouteStop, StaffAdmin)


class StopSerializer(serializers.ModelSerializer):
    class Meta:
        model = BoardingStop
        fields = ["stop_id", "stop_name", "stop_type", "barangay", "latitude", "longitude", "is_verified", "updated_at"]
        read_only_fields = ["updated_at"]

    def validate_stop_name(self, v):
        v = v.strip()
        if not v:
            raise serializers.ValidationError("Stop name is required.")
        return v


class DestinationSerializer(serializers.ModelSerializer):
    nearest_stop_name = serializers.CharField(source="nearest_stop.stop_name", read_only=True)

    class Meta:
        model = DestinationArea
        fields = ["destination_id", "destination_name", "category", "municipality_city", "nearest_stop",
                  "nearest_stop_name", "latitude", "longitude", "is_verified", "updated_at"]
        read_only_fields = ["updated_at"]


class RouteSerializer(serializers.ModelSerializer):
    stop_count = serializers.SerializerMethodField()

    class Meta:
        model = DatscoRoute
        fields = ["route_id", "route_code", "route_name", "operator", "avg_speed_kmh", "line_color_hex", "route_geom",
                  "is_active", "is_verified", "stop_count", "updated_at"]
        read_only_fields = ["updated_at"]

    def get_stop_count(self, obj):
        return obj.route_stops.count()

    def validate_line_color_hex(self, v):
        import re
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", v):
            raise serializers.ValidationError("Use a color like #2864d8.")
        return v

    def validate_route_code(self, v):
        v = v.strip()
        if not v:
            raise serializers.ValidationError("Route code is required.")
        return v

    def validate_route_geom(self, v):
        if v is None:
            return v
        ok = isinstance(v, list) and all(isinstance(p, list) and len(p) == 2 and all(isinstance(c, (int, float)) for c in p) for p in v)
        if not ok:
            raise serializers.ValidationError("Expected a list of [lat, lng] pairs.")
        return v


class RouteStopsInSerializer(serializers.Serializer):
    stops = serializers.ListField(child=serializers.DictField(), allow_empty=True, max_length=500)

    def validate_stops(self, items):
        out, prev = [], None
        for i, it in enumerate(items, start=1):
            try:
                sid = int(it.get("stop_id"))
            except (TypeError, ValueError):
                raise serializers.ValidationError("Row %d: stop_id is required." % i)
            direction = it.get("direction", RouteStop.BOTH)
            if direction not in dict(RouteStop.DIRECTIONS):
                raise serializers.ValidationError("Row %d: invalid direction." % i)
            if sid == prev:
                raise serializers.ValidationError("Row %d: the same stop cannot appear twice in a row." % i)
            prev = sid
            out.append((sid, direction))
        existing = set(BoardingStop.objects.filter(pk__in=[s for s, _ in out]).values_list("pk", flat=True))
        missing = [s for s, _ in out if s not in existing]
        if missing:
            raise serializers.ValidationError("Unknown stop id(s): %s" % sorted(set(missing)))
        return out


class FareSerializer(serializers.ModelSerializer):
    route_code = serializers.CharField(source="route.route_code", read_only=True)
    boarding_stop_name = serializers.CharField(source="boarding_stop.stop_name", read_only=True)
    alighting_stop_name = serializers.CharField(source="alighting_stop.stop_name", read_only=True)

    class Meta:
        model = FareMatrix
        fields = ["fare_id", "route", "route_code", "boarding_stop", "boarding_stop_name", "alighting_stop",
                  "alighting_stop_name", "passenger_category", "fare_amount_php", "distance_km", "effective_date",
                  "is_verified", "updated_at"]
        read_only_fields = ["updated_at"]
        validators = []  # uniqueness handled below for clearer messages

    def validate(self, data):
        inst = self.instance
        route = data.get("route", inst.route if inst else None)
        b = data.get("boarding_stop", inst.boarding_stop if inst else None)
        a = data.get("alighting_stop", inst.alighting_stop if inst else None)
        cat = data.get("passenger_category", inst.passenger_category if inst else "Regular")
        if b == a:
            raise serializers.ValidationError({"alighting_stop": "Boarding and alighting stops must differ."})
        served = set(RouteStop.objects.filter(route=route).values_list("stop_id", flat=True))
        for field, stop in (("boarding_stop", b), ("alighting_stop", a)):
            if stop.pk not in served:
                raise serializers.ValidationError({field: "This stop is not on the selected route."})
        dup = FareMatrix.objects.filter(route=route, boarding_stop=b, alighting_stop=a, passenger_category=cat)
        if inst:
            dup = dup.exclude(pk=inst.pk)
        if dup.exists():
            raise serializers.ValidationError("A fare for this route, stop pair and passenger category already exists.")
        return data


class AuditSerializer(serializers.ModelSerializer):
    class Meta:
        model = AuditLog
        fields = ["log_id", "staff_username", "action_type", "target_entity", "target_id", "detail", "action_timestamp"]


class StaffSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, required=False, allow_blank=False, trim_whitespace=False)

    class Meta:
        model = StaffAdmin
        fields = ["id", "username", "office_role", "is_active", "last_login", "password"]
        read_only_fields = ["last_login"]

    def validate(self, data):
        if self.instance is None and not data.get("password"):
            raise serializers.ValidationError({"password": "Password is required."})
        if data.get("password"):
            try:
                validate_password(data["password"], self.instance or StaffAdmin(username=data.get("username", "")))
            except DjangoValidationError as e:
                raise serializers.ValidationError({"password": list(e.messages)})
        return data

    def create(self, validated):
        pw = validated.pop("password")
        user = StaffAdmin(**validated)
        user.set_password(pw)
        user.save()
        return user

    def update(self, inst, validated):
        pw = validated.pop("password", None)
        for k, v in validated.items():
            setattr(inst, k, v)
        if pw:
            inst.set_password(pw)
        inst.save()
        return inst


class PointSerializer(serializers.Serializer):
    """A trip end: either {lat,lng}, {stop_id} or {destination_id}."""
    lat = serializers.FloatField(required=False, min_value=-90, max_value=90)
    lng = serializers.FloatField(required=False, min_value=-180, max_value=180)
    stop_id = serializers.IntegerField(required=False)
    destination_id = serializers.IntegerField(required=False)
    label = serializers.CharField(required=False, max_length=120, allow_blank=True)

    def validate(self, d):
        if "destination_id" in d:
            obj = DestinationArea.objects.filter(pk=d["destination_id"]).select_related("nearest_stop").first()
            if not obj:
                raise serializers.ValidationError("Unknown destination.")
            return dict(lat=obj.latitude, lng=obj.longitude, label=obj.destination_name, stop_id=obj.nearest_stop_id)
        if "stop_id" in d:
            obj = BoardingStop.objects.filter(pk=d["stop_id"]).first()
            if not obj:
                raise serializers.ValidationError("Unknown stop.")
            return dict(lat=obj.latitude, lng=obj.longitude, label=obj.stop_name, stop_id=obj.pk)
        if "lat" in d and "lng" in d:
            return dict(lat=d["lat"], lng=d["lng"], label=d.get("label", "").strip() or None)
        raise serializers.ValidationError("Provide lat+lng, stop_id or destination_id.")


class PlanRequestSerializer(serializers.Serializer):
    origin = PointSerializer()
    destination = PointSerializer()
    passenger_type = serializers.ChoiceField(choices=[c for c, _ in FareMatrix.CATEGORIES], default="Regular")
