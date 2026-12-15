from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter(trailing_slash=True)
router.register("admin/routes", views.RouteViewSet, basename="admin-dashboard")
router.register("admin/routes", views.RouteViewSet, basename="admin-routes")
router.register("admin/stops", views.StopViewSet, basename="admin-stops")
router.register("admin/fares", views.FareViewSet, basename="admin-fares")
router.register("admin/destinations", views.DestinationViewSet, basename="admin-destinations")
router.register("admin/staff", views.StaffViewSet, basename="admin-staff")
router.register("admin/audit-logs", views.AuditViewSet, basename="admin-audit")

urlpatterns = [
    path("health/", views.health),
    path("meta/", views.meta),
    path("routes/", views.public_routes),
    path("stops/", views.public_stops),
    path("destinations/", views.public_destinations),
    path("nearby/", views.nearby),
    path("plan/", views.plan),
    path("auth/login/", views.login),
    path("auth/logout/", views.logout),
    path("auth/me/", views.me),
    path("admin/overview/", views.overview),
    path("admin/graph/rebuild/", views.rebuild),
    path("admin/accuracy/", views.accuracy),
    path("", include(router.urls)),
]
