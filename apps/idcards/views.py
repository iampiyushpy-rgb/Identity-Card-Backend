from rest_framework import viewsets, permissions, status, serializers
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser
from rest_framework.response import Response
from django.db.models import Q
from apps.schools.models import School
from core.permissions import IsSchoolOrTeacher, IsSchoolAdmin
from core.utils import OptionalResultsSetPagination, MAX_TEMPLATE_FILE_BYTES, validate_uploaded_raster_image
from .models import IDCardTemplate, IDCardBatch
from .serializers import IDCardTemplateSerializer, IDCardBatchSerializer
from .template_detector import detect_raster_template_fields, detect_svg_template_fields


class IDCardTemplateViewSet(viewsets.ModelViewSet):
    serializer_class = IDCardTemplateSerializer
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    pagination_class = OptionalResultsSetPagination

    def get_permissions(self):
        if self.action in ['list', 'retrieve']:
            return [IsSchoolOrTeacher()]
        return [IsSchoolAdmin()]

    def get_queryset(self):
        user = self.request.user
        school_id = self.request.query_params.get('school_id') or self.request.query_params.get('school')
        target_type = self.request.query_params.get('target_type')
        qs = IDCardTemplate.objects.select_related('school')
        if target_type in ('student', 'teacher'):
            qs = qs.filter(Q(target_type=target_type) | Q(is_sample=True))
        if user.is_superuser or user.role == 'admin':
            if school_id:
                return qs.filter(Q(school_id=school_id) | Q(school__isnull=True))
            return qs.all()
        elif user.school:
            return qs.filter(Q(school=user.school) | Q(school__isnull=True))
        return qs.filter(school__isnull=True)

    def perform_create(self, serializer):
        user = self.request.user
        if serializer.validated_data.get('is_sample'):
            serializer.save(school=None, is_default=False)
            return
        if user.school and not (user.is_superuser or user.role == 'admin'):
            instance = serializer.save(school=user.school)
        elif user.is_superuser or user.role == 'admin':
            instance = serializer.save()
        else:
            raise PermissionDenied("No associated school found for template creation.")

        if instance.school and instance.is_default:
            IDCardTemplate.objects.filter(
                school=instance.school,
                target_type=instance.target_type,
            ).exclude(id=instance.id).update(is_default=False)

    def perform_update(self, serializer):
        instance = serializer.instance
        if instance.school is None and not instance.is_sample and not (self.request.user.is_superuser or self.request.user.role == 'admin'):
            raise permissions.PermissionDenied("You cannot modify a system default template.")
        updated = serializer.save()
        if updated.school and updated.is_default:
            IDCardTemplate.objects.filter(
                school=updated.school,
                target_type=updated.target_type,
            ).exclude(id=updated.id).update(is_default=False)

    @action(detail=False, methods=['post'], url_path='detect_fields')
    def detect_fields(self, request):
        """Inspect uploaded SVG/PNG/JPG ID card template and return detected fields and photo frame."""
        uploaded = request.FILES.get('file')
        if not uploaded:
            return Response({'error': 'Template file is required.'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            validate_uploaded_raster_image(uploaded, max_bytes=MAX_TEMPLATE_FILE_BYTES, allow_svg=True)
        except serializers.ValidationError as exc:
            msg = exc.detail[0] if isinstance(exc.detail, list) else str(exc.detail)
            return Response({'error': str(msg)}, status=status.HTTP_400_BAD_REQUEST)

        target_type = request.data.get('target_type', 'student')
        if target_type not in ('student', 'teacher'):
            target_type = 'student'

        filename = (uploaded.name or '').lower()
        content_type = (uploaded.content_type or '').lower()
        if filename.endswith('.svg') or 'svg' in content_type:
            svg_text = uploaded.read().decode('utf-8', errors='replace')
            result = detect_svg_template_fields(svg_text)
            if not result.get('svgContent'):
                return Response({'error': 'Invalid or unsafe SVG template file.'}, status=status.HTTP_400_BAD_REQUEST)
            return Response(result, status=status.HTTP_200_OK)

        try:
            uploaded.seek(0)
            result = detect_raster_template_fields(uploaded, target_type=target_type)
            return Response(result, status=status.HTTP_200_OK)
        except Exception as exc:
            return Response(
                {'error': f'Could not process uploaded template image: {exc}'},
                status=status.HTTP_400_BAD_REQUEST,
            )

    def perform_destroy(self, instance):
        if instance.school is None and not instance.is_sample and not (self.request.user.is_superuser or self.request.user.role == 'admin'):
            raise permissions.PermissionDenied("You cannot delete a system default template.")
        if instance.front_template:
            instance.front_template.delete(save=False)
        if instance.back_template:
            instance.back_template.delete(save=False)
        instance.delete()


class IDCardBatchViewSet(viewsets.ModelViewSet):
    serializer_class = IDCardBatchSerializer
    pagination_class = OptionalResultsSetPagination

    def get_permissions(self):
        if self.action in ['list', 'retrieve']:
            return [IsSchoolOrTeacher()]
        return [IsSchoolAdmin()]

    def get_queryset(self):
        user = self.request.user
        qs = IDCardBatch.objects.select_related('school', 'template', 'session', 'class_level', 'section')
        if user.is_superuser or user.role == 'admin':
            school_id = self.request.query_params.get('school_id')
            return qs.filter(school_id=school_id) if school_id else qs.all()
        elif user.school:
            return qs.filter(school=user.school)
        return IDCardBatch.objects.none()

    def perform_create(self, serializer):
        user = self.request.user
        if user.is_superuser or user.role == 'admin':
            school_id = self.request.data.get('school') or self.request.data.get('school_id')
            school = School.objects.filter(id=school_id).first() if school_id else None
            if not school:
                session = serializer.validated_data.get('session')
                school = session.school if session else None
            if not school:
                raise serializers.ValidationError({"school": "School is required to create an ID card batch."})
            serializer.save(school=school)
        elif user.school:
            serializer.save(school=user.school)
        else:
            raise PermissionDenied("No associated school found.")
