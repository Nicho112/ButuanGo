from rest_framework.permissions import SAFE_METHODS, BasePermission


class StaffRolePermission(BasePermission):
    """Any signed-in staff may read; writes need one of view.write_roles (default ADMIN, DATSCO)."""

    def has_permission(self, request, view):
        u = request.user
        if not (u and u.is_authenticated and u.is_active):
            return False
        roles = getattr(view, "read_roles", None)
        if request.method in SAFE_METHODS:
            return roles is None or u.office_role in roles
        return u.office_role in getattr(view, "write_roles", ("ADMIN", "DATSCO"))
