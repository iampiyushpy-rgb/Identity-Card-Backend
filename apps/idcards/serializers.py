import os
from django.core.files.base import ContentFile
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from core.utils import MAX_TEMPLATE_FILE_BYTES, validate_uploaded_raster_image
from .models import IDCardTemplate, IDCardBatch
from .template_detector import sanitize_svg_content


class IDCardTemplateSerializer(serializers.ModelSerializer):
    school_name = serializers.CharField(source='school.name', read_only=True)
    school_id = serializers.IntegerField(write_only=True, required=False, allow_null=True)
    source_template_id = serializers.IntegerField(write_only=True, required=False, allow_null=True)
    source_front_template_id = serializers.IntegerField(write_only=True, required=False, allow_null=True)
    source_back_template_id = serializers.IntegerField(write_only=True, required=False, allow_null=True)
    clear_front_template = serializers.BooleanField(write_only=True, required=False, default=False)
    clear_back_template = serializers.BooleanField(write_only=True, required=False, default=False)

    class Meta:
        model = IDCardTemplate
        fields = [
            'id', 'school', 'school_id', 'school_name',
            'source_template_id', 'source_front_template_id', 'source_back_template_id',
            'name', 'target_type', 'layout', 'primary_color', 'secondary_color', 'header_background',
            'front_template', 'back_template', 'front_svg_content', 'back_svg_content',
            'field_mappings', 'clear_front_template', 'clear_back_template',
            'show_blood_group', 'show_emergency_contact',
            'show_barcode', 'show_address', 'is_default', 'is_sample', 'created_at'
        ]
        read_only_fields = ['id', 'school', 'created_at']

    def to_internal_value(self, data):
        if hasattr(data, 'copy') and data.get('field_mappings') == '':
            mutable = data.copy()
            mutable['field_mappings'] = '{}'
            return super().to_internal_value(mutable)
        return super().to_internal_value(data)

    def _validate_template_file(self, uploaded):
        if not uploaded:
            return uploaded
        validate_uploaded_raster_image(uploaded, max_bytes=MAX_TEMPLATE_FILE_BYTES, allow_svg=True)
        if (uploaded.name or '').lower().endswith('.svg'):
            pos = uploaded.tell() if hasattr(uploaded, 'tell') else 0
            try:
                uploaded.seek(0)
                raw = uploaded.read().decode('utf-8', errors='replace')
                if not sanitize_svg_content(raw):
                    raise serializers.ValidationError("Invalid or unsafe SVG template file.")
            finally:
                if hasattr(uploaded, 'seek'):
                    uploaded.seek(pos)
        return uploaded

    def validate_front_template(self, value):
        return self._validate_template_file(value)

    def validate_back_template(self, value):
        return self._validate_template_file(value)

    def validate_front_svg_content(self, value):
        return sanitize_svg_content(value) if (value or '').strip() else ''

    def validate_back_svg_content(self, value):
        return sanitize_svg_content(value) if (value or '').strip() else ''

    def validate(self, attrs):
        request = self.context.get('request')
        user = request.user if request else None
        is_admin = bool(user and (user.is_superuser or user.role == 'admin'))

        if 'school_id' in attrs and not is_admin:
            requested_sid = attrs.get('school_id')
            user_sid = user.school.id if user and user.school else None
            if requested_sid is None or requested_sid != user_sid:
                raise PermissionDenied("You are not permitted to assign templates to another school.")
        return attrs

    def _apply_source_template_assets(
        self,
        validated_data,
        source_template_id,
        user,
        clear_front,
        clear_back,
        existing=None,
        source_front_id=None,
        source_back_id=None,
    ):
        """Copy template image/SVG assets from saved sample template(s) for front and/or back side."""
        front_id = source_front_id or source_template_id
        back_id = source_back_id or source_template_id
        if not front_id and not back_id:
            return

        is_admin = bool(user and (user.is_superuser or user.role == 'admin'))

        def _fetch_accessible_source(tpl_id):
            if not tpl_id:
                return None
            src = IDCardTemplate.objects.filter(id=tpl_id).first()
            if not src:
                raise serializers.ValidationError({"source_template_id": "Selected sample template does not exist."})
            if src.school_id and not is_admin and src.school_id != getattr(user, 'school_id', None):
                raise PermissionDenied("You are not permitted to copy templates from another school.")
            return src

        def _clone_file_field(field_file):
            if not field_file:
                return None
            filename = os.path.basename(field_file.name) or 'sample_template.png'
            field_file.open('rb')
            try:
                return ContentFile(field_file.read(), name=filename)
            finally:
                field_file.close()

        src_front = _fetch_accessible_source(front_id)
        if src_front and not clear_front and not validated_data.get('front_template'):
            front_file = src_front.front_template or src_front.back_template
            front_svg = src_front.front_svg_content or src_front.back_svg_content
            if front_file:
                if existing and existing.front_template:
                    existing.front_template.delete(save=False)
                validated_data['front_template'] = _clone_file_field(front_file)
            elif existing and existing.front_template and front_svg:
                existing.front_template.delete(save=False)
                validated_data['front_template'] = None
            if not (validated_data.get('front_svg_content') or '').strip() and front_svg:
                validated_data['front_svg_content'] = front_svg

        src_back = src_front if (back_id and back_id == front_id) else _fetch_accessible_source(back_id)
        if src_back and not clear_back and not validated_data.get('back_template'):
            # When an explicit back sample card is chosen, prefer its primary front image if it has no back_template
            back_file = (
                (src_back.front_template or src_back.back_template)
                if source_back_id
                else src_back.back_template
            )
            back_svg = (
                (src_back.front_svg_content or src_back.back_svg_content)
                if source_back_id
                else src_back.back_svg_content
            )
            if back_file:
                if existing and existing.back_template:
                    existing.back_template.delete(save=False)
                validated_data['back_template'] = _clone_file_field(back_file)
            elif existing and existing.back_template and back_svg:
                existing.back_template.delete(save=False)
                validated_data['back_template'] = None
            if not (validated_data.get('back_svg_content') or '').strip() and back_svg:
                validated_data['back_svg_content'] = back_svg

    def create(self, validated_data):
        school_id = validated_data.pop('school_id', None)
        source_template_id = validated_data.pop('source_template_id', None)
        source_front_id = validated_data.pop('source_front_template_id', None)
        source_back_id = validated_data.pop('source_back_template_id', None)
        clear_front = validated_data.pop('clear_front_template', False)
        clear_back = validated_data.pop('clear_back_template', False)
        request = self.context.get('request')
        user = request.user if request else None
        is_admin = bool(user and (user.is_superuser or user.role == 'admin'))

        if clear_front:
            validated_data['front_template'] = None
            validated_data['front_svg_content'] = ''
        if clear_back:
            validated_data['back_template'] = None
            validated_data['back_svg_content'] = ''

        if validated_data.get('is_sample'):
            validated_data['school'] = None
            validated_data['is_default'] = False
        elif is_admin and school_id:
            from apps.schools.models import School
            school_obj = School.objects.filter(id=school_id).first()
            if not school_obj:
                raise serializers.ValidationError({"school_id": "Selected school does not exist."})
            validated_data['school'] = school_obj

        self._apply_source_template_assets(
            validated_data,
            source_template_id,
            user,
            clear_front,
            clear_back,
            source_front_id=source_front_id,
            source_back_id=source_back_id,
        )
        return super().create(validated_data)

    def update(self, instance, validated_data):
        school_id = validated_data.pop('school_id', None)
        source_template_id = validated_data.pop('source_template_id', None)
        source_front_id = validated_data.pop('source_front_template_id', None)
        source_back_id = validated_data.pop('source_back_template_id', None)
        clear_front = validated_data.pop('clear_front_template', False)
        clear_back = validated_data.pop('clear_back_template', False)
        request = self.context.get('request')
        user = request.user if request else None
        is_admin = bool(user and (user.is_superuser or user.role == 'admin'))

        if clear_front:
            if instance.front_template:
                instance.front_template.delete(save=False)
            validated_data['front_template'] = None
            validated_data['front_svg_content'] = ''
        elif validated_data.get('front_template') and instance.front_template:
            instance.front_template.delete(save=False)

        if clear_back:
            if instance.back_template:
                instance.back_template.delete(save=False)
            validated_data['back_template'] = None
            validated_data['back_svg_content'] = ''
        elif validated_data.get('back_template') and instance.back_template:
            instance.back_template.delete(save=False)

        self._apply_source_template_assets(
            validated_data,
            source_template_id,
            user,
            clear_front,
            clear_back,
            existing=instance,
            source_front_id=source_front_id,
            source_back_id=source_back_id,
        )

        if validated_data.get('is_sample'):
            validated_data['school'] = None
            validated_data['is_default'] = False
        elif is_admin and school_id is not None:
            if school_id:
                from apps.schools.models import School
                school_obj = School.objects.filter(id=school_id).first()
                if not school_obj:
                    raise serializers.ValidationError({"school_id": "Selected school does not exist."})
                validated_data['school'] = school_obj
            else:
                validated_data['school'] = None
        return super().update(instance, validated_data)


class IDCardBatchSerializer(serializers.ModelSerializer):
    template_name = serializers.CharField(source='template.name', read_only=True)
    session_name = serializers.CharField(source='session.name', read_only=True)
    class_name = serializers.CharField(source='class_level.name', read_only=True)
    section_name = serializers.CharField(source='section.name', read_only=True)

    class Meta:
        model = IDCardBatch
        fields = [
            'id', 'school', 'template', 'template_name',
            'session', 'session_name', 'class_level', 'class_name',
            'section', 'section_name', 'total_cards', 'status', 'created_at'
        ]
        read_only_fields = ['id', 'school', 'created_at']
