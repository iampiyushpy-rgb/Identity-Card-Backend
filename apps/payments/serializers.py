from rest_framework import serializers
from .models import Payment

class PaymentSerializer(serializers.ModelSerializer):
    school_name = serializers.CharField(source='school.name', read_only=True)
    school_code = serializers.CharField(source='school.code', read_only=True)

    class Meta:
        model = Payment
        fields = [
            'id', 'school', 'school_name', 'school_code',
            'amount', 'payment_date', 'transaction_id',
            'payment_mode', 'payment_type', 'status', 'receipt_number',
            'description', 'created_at'
        ]
        read_only_fields = ['id', 'receipt_number', 'transaction_id', 'created_at']

    def validate_amount(self, value):
        if value is None or value <= 0:
            raise serializers.ValidationError("Payment amount must be greater than zero.")
        return value
