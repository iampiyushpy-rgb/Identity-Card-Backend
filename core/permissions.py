from rest_framework import permissions


def _is_active_tenant_user(user):
    """Ensure non-admin users belong to an active school and (for teachers) active teacher profile."""
    if not user or not user.is_authenticated or not user.is_active:
        return False
    if user.is_superuser or user.role == 'admin':
        return True
    if user.school and user.school.status != 'active':
        return False
    if user.role == 'teacher' and hasattr(user, 'teacher_profile') and not user.teacher_profile.is_active:
        return False
    return True


class IsSuperAdmin(permissions.BasePermission):
    """Allows access only to Super Admins / Platform Admins."""

    def has_permission(self, request, view):
        return bool(
            request.user
            and request.user.is_authenticated
            and request.user.is_active
            and (request.user.role == 'admin' or request.user.is_superuser)
        )


class IsSchoolAdmin(permissions.BasePermission):
    """Allows access to active School Admins or Super Admins."""

    def has_permission(self, request, view):
        return bool(
            _is_active_tenant_user(request.user)
            and (request.user.role in ['school', 'admin'] or request.user.is_superuser)
        )


class IsTeacher(permissions.BasePermission):
    """Allows access to active Teachers."""

    def has_permission(self, request, view):
        return bool(
            _is_active_tenant_user(request.user)
            and request.user.role == 'teacher'
        )


class IsSchoolOrTeacher(permissions.BasePermission):
    """Allows access to active School Admins, Teachers, and Super Admins."""

    def has_permission(self, request, view):
        return bool(
            _is_active_tenant_user(request.user)
            and (request.user.role in ['school', 'teacher', 'admin'] or request.user.is_superuser)
        )
