from django.db import transaction
from rest_framework import viewsets, serializers
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from apps.schools.models import School
from .models import AcademicSession, ClassLevel, Section
from .serializers import AcademicSessionSerializer, ClassLevelSerializer, SectionSerializer
from core.permissions import IsSchoolOrTeacher, IsSchoolAdmin
from core.utils import OptionalResultsSetPagination


class BaseSchoolIsolatedViewSet(viewsets.ModelViewSet):
    pagination_class = OptionalResultsSetPagination

    def get_permissions(self):
        if self.action in ['list', 'retrieve']:
            return [IsSchoolOrTeacher()]
        return [IsSchoolAdmin()]

    def get_queryset(self):
        user = self.request.user
        if user.is_superuser or user.role == 'admin':
            school_id = self.request.query_params.get('school_id')
            if school_id:
                return self.model_class.objects.filter(school_id=school_id)
            return self.model_class.objects.all()
        elif user.school:
            return self.model_class.objects.filter(school=user.school)
        return self.model_class.objects.none()

    def _resolve_admin_school(self, serializer):
        school_id = self.request.data.get('school') or self.request.data.get('school_id')
        if school_id:
            school = School.objects.filter(id=school_id).first()
            if not school:
                raise serializers.ValidationError({"school": "Invalid school specified."})
            return school
        class_level = serializer.validated_data.get('class_level')
        if class_level and hasattr(class_level, 'school'):
            return class_level.school
        return None

    def perform_create(self, serializer):
        user = self.request.user
        if user.is_superuser or user.role == 'admin':
            school = self._resolve_admin_school(serializer)
            if not school:
                raise serializers.ValidationError({"school": "School ID is required when creating records as Super Admin."})
            serializer.save(school=school)
        elif user.school:
            serializer.save(school=user.school)
        else:
            raise PermissionDenied("No associated school found for your account.")


class AcademicSessionViewSet(BaseSchoolIsolatedViewSet):
    model_class = AcademicSession
    serializer_class = AcademicSessionSerializer
    queryset = AcademicSession.objects.all()

    @action(detail=True, methods=['post'], permission_classes=[IsSchoolAdmin])
    def activate(self, request, pk=None):
        """Set the selected academic session as the single active session for its school."""
        session = self.get_object()
        with transaction.atomic():
            AcademicSession.objects.filter(school=session.school).exclude(id=session.id).update(is_active=False)
            session.is_active = True
            session.save(update_fields=['is_active'])
        return Response(AcademicSessionSerializer(session).data)


class ClassLevelViewSet(BaseSchoolIsolatedViewSet):
    model_class = ClassLevel
    serializer_class = ClassLevelSerializer
    queryset = ClassLevel.objects.prefetch_related('sections__teacher__user', 'students').all()

    def get_queryset(self):
        qs = super().get_queryset().prefetch_related('sections__teacher__user', 'students')
        user = self.request.user
        if user.role == 'teacher' and hasattr(user, 'teacher_profile'):
            assigned_class_ids = user.teacher_profile.assigned_sections.values_list('class_level_id', flat=True)
            return qs.filter(id__in=assigned_class_ids).distinct()
        return qs


class SectionViewSet(BaseSchoolIsolatedViewSet):
    model_class = Section
    serializer_class = SectionSerializer
    queryset = Section.objects.select_related('school', 'class_level', 'teacher__user').all()

    def get_queryset(self):
        qs = super().get_queryset().select_related('school', 'class_level', 'teacher__user')
        user = self.request.user
        if user.role == 'teacher' and hasattr(user, 'teacher_profile'):
            assigned_section_ids = user.teacher_profile.assigned_sections.values_list('id', flat=True)
            qs = qs.filter(id__in=assigned_section_ids)
        class_id = self.request.query_params.get('class_id')
        if class_id:
            qs = qs.filter(class_level_id=class_id)
        return qs
