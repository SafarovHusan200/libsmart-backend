from rest_framework.permissions import BasePermission

STAFF_ROLES = ("admin", "director", "employee")


class IsLibraryStaff(BasePermission):
    """Faqat kutubxona xodimlari (admin, direktor, xodim) yoki Django staff."""

    message = "Bu amal faqat kutubxona xodimlari uchun ruxsat etilgan."

    def has_permission(self, request, view):
        user = request.user
        if not user or not user.is_authenticated:
            return False
        return bool(user.is_staff or user.is_superuser or user.role in STAFF_ROLES)
