from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from django.db.models import Sum
from .models import Payment
from .serializers import PaymentSerializer
from core.permissions import IsSuperAdmin, IsSchoolAdmin
from core.utils import OptionalResultsSetPagination


class PaymentViewSet(viewsets.ModelViewSet):
    serializer_class = PaymentSerializer
    pagination_class = OptionalResultsSetPagination

    def get_permissions(self):
        if self.action in ['create', 'update', 'partial_update', 'destroy']:
            return [IsSuperAdmin()]
        return [IsSchoolAdmin()]

    def get_queryset(self):
        user = self.request.user
        qs = Payment.objects.select_related('school')
        if user.is_superuser or user.role == 'admin':
            school_id = self.request.query_params.get('school_id')
            if school_id:
                qs = qs.filter(school_id=school_id)
            return qs
        elif user.school:
            return qs.filter(school=user.school)
        return Payment.objects.none()

    @action(detail=False, methods=['get'])
    def summary(self, request):
        qs = self.get_queryset()
        completed_qs = qs.filter(status='completed')
        total_completed = completed_qs.aggregate(total=Sum('amount'))['total'] or 0
        total_advance = completed_qs.filter(payment_type='advance').aggregate(total=Sum('amount'))['total'] or 0
        total_regular = completed_qs.filter(payment_type='regular').aggregate(total=Sum('amount'))['total'] or 0
        total_pending = qs.filter(status='pending').aggregate(total=Sum('amount'))['total'] or 0
        return Response({
            "total_completed": float(total_completed),
            "total_advance": float(total_advance),
            "total_regular": float(total_regular),
            "total_pending": float(total_pending),
            "total_transactions": qs.count()
        })
