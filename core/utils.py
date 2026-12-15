import os
import re
import uuid
from io import BytesIO
from PIL import Image, UnidentifiedImageError
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.pagination import PageNumberPagination


MAX_UPLOAD_IMAGE_BYTES = 5 * 1024 * 1024
MAX_TEMPLATE_FILE_BYTES = 10 * 1024 * 1024
ALLOWED_IMAGE_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp', '.gif', '.bmp'}
USERNAME_PATTERN = re.compile(r'^[\w.@+-]+$')


def student_photo_upload_path(instance, filename):
    """Generate clean upload path for student photos."""
    ext = filename.split('.')[-1].lower() if '.' in filename else 'jpg'
    filename = f"{uuid.uuid4().hex[:12]}.{ext}"
    school_id = instance.school.id if instance.school else 'general'
    return os.path.join('student_photos', f'school_{school_id}', filename)


def teacher_photo_upload_path(instance, filename):
    """Generate clean upload path for teacher photos."""
    ext = filename.split('.')[-1].lower() if '.' in filename else 'jpg'
    filename = f"{uuid.uuid4().hex[:12]}.{ext}"
    school_id = instance.school.id if instance.school else 'general'
    return os.path.join('teacher_photos', f'school_{school_id}', filename)


def school_logo_upload_path(instance, filename):
    """Generate clean upload path for school logos."""
    ext = filename.split('.')[-1].lower() if '.' in filename else 'png'
    filename = f"logo_{uuid.uuid4().hex[:8]}.{ext}"
    return os.path.join('school_logos', filename)


def idcard_template_upload_path(instance, filename):
    """Generate clean upload path for school ID card template assets (SVG/PNG/JPG)."""
    ext = filename.split('.')[-1].lower() if '.' in filename else 'png'
    clean_name = f"tpl_{uuid.uuid4().hex[:12]}.{ext}"
    school_id = instance.school.id if instance.school else 'default'
    return os.path.join('idcard_templates', f'school_{school_id}', clean_name)


ALLOWED_RASTER_FORMATS = {'JPEG', 'PNG', 'WEBP', 'GIF', 'BMP', 'MPO', 'TIFF'}


def validate_raster_bytes(raw_bytes):
    """Verify raw bytes parse as a supported raster image with non-zero dimensions."""
    if not raw_bytes:
        raise serializers.ValidationError("Uploaded image file is empty.")
    try:
        with Image.open(BytesIO(raw_bytes)) as img:
            img_format = (img.format or '').upper()
            width, height = img.size
            if img_format not in ALLOWED_RASTER_FORMATS or width <= 0 or height <= 0:
                raise serializers.ValidationError("Unsupported or invalid raster image format.")
    except serializers.ValidationError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, EOFError) as exc:
        raise serializers.ValidationError(f"Invalid or corrupted image file: {exc}")


def validate_uploaded_raster_image(uploaded_file, max_bytes=MAX_UPLOAD_IMAGE_BYTES, allow_svg=False):
    """Validate uploaded file extension, size, and actual raster image headers via Pillow."""
    if not uploaded_file:
        return
    name = uploaded_file.name or ''
    ext = os.path.splitext(os.path.basename(name))[1].lower()

    if allow_svg and ext == '.svg':
        if uploaded_file.size and uploaded_file.size > max_bytes:
            raise serializers.ValidationError(f"Template file exceeds maximum size of {max_bytes // (1024 * 1024)}MB.")
        return

    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        raise serializers.ValidationError(
            f"Unsupported image extension '{ext or 'none'}'. Allowed: JPG, JPEG, PNG, WEBP, GIF, BMP."
        )
    if uploaded_file.size and uploaded_file.size > max_bytes:
        raise serializers.ValidationError(f"Image file exceeds maximum size of {max_bytes // (1024 * 1024)}MB.")

    pos = uploaded_file.tell() if hasattr(uploaded_file, 'tell') else 0
    try:
        uploaded_file.seek(0)
        raw = uploaded_file.read()
        validate_raster_bytes(raw)
    finally:
        if hasattr(uploaded_file, 'seek'):
            uploaded_file.seek(pos)


class OptionalResultsSetPagination(PageNumberPagination):
    """Standard pagination that can be bypassed explicitly with ?no_page=true."""
    page_size = 20
    page_size_query_param = 'page_size'
    max_page_size = 5000

    def paginate_queryset(self, queryset, request, view=None):
        if (
            request.query_params.get('no_page') == 'true'
            or request.query_params.get('all') == 'true'
            or request.query_params.get('page_size') == 'all'
        ):
            return None
        return super().paginate_queryset(queryset, request, view=view)


StandardResultsSetPagination = OptionalResultsSetPagination


def api_response(success=True, message="", data=None, status_code=200):
    """Consistent API response wrapper."""
    payload = {
        "success": success,
        "message": message,
        "data": data,
    }
    return Response(payload, status=status_code)
