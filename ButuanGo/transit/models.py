"""Relational schema following Figure 3 (ERD) of the study.

Spatial columns are stored as plain latitude/longitude (WGS84 / SRID 4326) so the
project runs without GDAL. Every table maps 1:1 to the ERD and can be migrated to
PostGIS geometry columns later without changing the API.
"""
from django.contrib.auth.models import AbstractUser
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

LAT = [MinValueValidator(-90), MaxValueValidator(90)]
LNG = [MinValueValidator(-180), MaxValueValidator(180)]


class StaffAdmin(AbstractUser):
    """staff_admins: username, hashed password (PBKDF2), office role, last_login."""
    ADMIN, DATSCO, CTTMD = "ADMIN", "DATSCO", "CTTMD"
    ROLES = [(ADMIN, "Admin Staff"), (DATSCO, "DATSCO"), (CTTMD, "CTTMD / LTFRB")]
    office_role = models.CharField(max_length=10, choices=ROLES, default=CTTMD)

    class Meta:
        db_table = "staff_admins"

    def save(self, *args, **kwargs):
        if self.is_superuser:
            self.office_role = self.ADMIN
        super().save(*args, **kwargs)

    @property
    def can_edit_data(self):
        return self.office_role in (self.ADMIN, self.DATSCO)


class BoardingStop(models.Model):
    STOP, TERMINAL, TRANSFER = "Stop", "Terminal", "Transfer Point"
    TYPES = [(STOP, STOP), (TERMINAL, TERMINAL), (TRANSFER, TRANSFER)]
    stop_id = models.AutoField(primary_key=True)
    stop_name = models.CharField(max_length=120)
    stop_type = models.CharField(max_length=20, choices=TYPES, default=STOP)
    barangay = models.CharField(max_length=80, blank=True)
    latitude = models.FloatField(validators=LAT)
    longitude = models.FloatField(validators=LNG)
    is_verified = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "boarding_stops"
        ordering = ["stop_name"]

    def __str__(self):
        return self.stop_name


class DestinationArea(models.Model):
    CATEGORIES = [(c, c) for c in ("Barangay", "Terminal", "Market", "School", "POI")]
    destination_id = models.AutoField(primary_key=True)
    nearest_stop = models.ForeignKey(BoardingStop, on_delete=models.PROTECT, related_name="destinations")
    destination_name = models.CharField(max_length=120)
    category = models.CharField(max_length=20, choices=CATEGORIES, default="POI")
    municipality_city = models.CharField(max_length=80, default="Butuan City")
    latitude = models.FloatField(validators=LAT)
    longitude = models.FloatField(validators=LNG)
    is_verified = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "destination_areas"
        ordering = ["destination_name"]

    def __str__(self):
        return self.destination_name


class DatscoRoute(models.Model):
    route_id = models.AutoField(primary_key=True)
    route_code = models.CharField(max_length=20, unique=True)
    route_name = models.CharField(max_length=120)
    operator = models.CharField(max_length=60, default="DATSCO")
    avg_speed_kmh = models.FloatField(default=20.0, validators=[MinValueValidator(1), MaxValueValidator(120)])
    line_color_hex = models.CharField(max_length=7, default="#2864d8")
    route_geom = models.JSONField(null=True, blank=True)  # optional road-following polyline [[lat,lng],...]
    is_active = models.BooleanField(default=True)  # False = archived
    is_verified = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "datsco_routes"
        ordering = ["route_code"]

    def __str__(self):
        return self.route_code


class RouteStop(models.Model):
    BOTH, OUTBOUND, INBOUND = "Both", "Outbound", "Inbound"
    DIRECTIONS = [(BOTH, BOTH), (OUTBOUND, OUTBOUND), (INBOUND, INBOUND)]
    route_stop_id = models.AutoField(primary_key=True)
    route = models.ForeignKey(DatscoRoute, on_delete=models.CASCADE, related_name="route_stops")
    stop = models.ForeignKey(BoardingStop, on_delete=models.PROTECT, related_name="route_stops")
    stop_sequence = models.PositiveIntegerField()
    direction = models.CharField(max_length=10, choices=DIRECTIONS, default=BOTH)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "route_stops"
        ordering = ["route_id", "stop_sequence"]
        constraints = [models.UniqueConstraint(fields=["route", "stop_sequence"], name="uniq_route_sequence")]


class FareMatrix(models.Model):
    CATEGORIES = [(c, c) for c in ("Regular", "Student", "Senior", "PWD")]
    fare_id = models.AutoField(primary_key=True)
    route = models.ForeignKey(DatscoRoute, on_delete=models.CASCADE, related_name="fares")
    boarding_stop = models.ForeignKey(BoardingStop, on_delete=models.PROTECT, related_name="fares_from")
    alighting_stop = models.ForeignKey(BoardingStop, on_delete=models.PROTECT, related_name="fares_to")
    passenger_category = models.CharField(max_length=10, choices=CATEGORIES, default="Regular")
    fare_amount_php = models.DecimalField(max_digits=7, decimal_places=2, validators=[MinValueValidator(0)])
    distance_km = models.FloatField(null=True, blank=True, validators=[MinValueValidator(0)])
    effective_date = models.DateField(null=True, blank=True)
    is_verified = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "fare_matrix"
        ordering = ["route_id", "boarding_stop_id", "alighting_stop_id"]
        constraints = [models.UniqueConstraint(
            fields=["route", "boarding_stop", "alighting_stop", "passenger_category"], name="uniq_fare")]


class GraphNode(models.Model):
    """Persisted snapshot of the routing graph (rebuilt automatically when data changes)."""
    node_id = models.IntegerField(primary_key=True)
    stop = models.ForeignKey(BoardingStop, null=True, on_delete=models.CASCADE, related_name="+")
    route = models.ForeignKey(DatscoRoute, null=True, on_delete=models.CASCADE, related_name="+")
    destination = models.ForeignKey(DestinationArea, null=True, on_delete=models.CASCADE, related_name="+")
    node_type = models.CharField(max_length=12)  # Stop / Terminal / Destination / Transfer
    latitude = models.FloatField()
    longitude = models.FloatField()

    class Meta:
        db_table = "graph_nodes"


class GraphEdge(models.Model):
    edge_id = models.IntegerField(primary_key=True)
    route = models.ForeignKey(DatscoRoute, null=True, on_delete=models.CASCADE, related_name="+")
    source_node_u = models.ForeignKey(GraphNode, on_delete=models.CASCADE, related_name="out_edges")
    target_node_v = models.ForeignKey(GraphNode, on_delete=models.CASCADE, related_name="in_edges")
    edge_type = models.CharField(max_length=20)  # Route Segment / Walking Link / Transfer Link
    length_km = models.FloatField()
    travel_time_min = models.FloatField()
    transfer_penalty_min = models.FloatField(default=0)
    edge_geom = models.JSONField(null=True)

    class Meta:
        db_table = "graph_edges"


class AuditLog(models.Model):
    log_id = models.AutoField(primary_key=True)
    staff = models.ForeignKey(StaffAdmin, null=True, on_delete=models.SET_NULL, related_name="audit_logs")
    staff_username = models.CharField(max_length=150, blank=True)  # kept even if the account is deleted
    action_type = models.CharField(max_length=20)  # Create / Update / Archive / Delete / Login / Rebuild
    target_entity = models.CharField(max_length=40)
    target_id = models.CharField(max_length=40, blank=True)
    detail = models.CharField(max_length=255, blank=True)
    action_timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "audit_logs"
        ordering = ["-action_timestamp", "-log_id"]
