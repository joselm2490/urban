from django.contrib import admin
from unfold.admin import ModelAdmin, TabularInline
from logistics.models import Shipment, ShipmentLeg, ShipmentEvent, DeliveryRoute, RouteStop, Invoice, InvoiceAuditLog


class ShipmentLegInline(TabularInline):
    model = ShipmentLeg
    extra = 0
    readonly_fields = ('leg_number', 'from_branch', 'to_branch', 'driver', 'vehicle', 'status', 'condition_status', 'received_by', 'dispatched_at', 'received_at')


class ShipmentEventInline(TabularInline):
    model = ShipmentEvent
    extra = 0
    readonly_fields = ('status', 'title', 'location_label', 'create_date')


@admin.register(Shipment)
class ShipmentAdmin(ModelAdmin):
    list_display = ('tracking_code', 'tenant', 'recipient_name', 'status', 'service_level', 'weight_kg', 'distance_km', 'quoted_price', 'assigned_driver', 'create_date')
    list_filter = ('tenant', 'status', 'service_level', 'create_date')
    search_fields = ('tracking_code', 'sender_name', 'recipient_name', 'destination_address')
    readonly_fields = ('tracking_code', 'create_date', 'write_date', 'delivered_at')
    inlines = [ShipmentLegInline, ShipmentEventInline]


@admin.register(ShipmentLeg)
class ShipmentLegAdmin(ModelAdmin):
    list_display = (
        'shipment', 'leg_number', 'from_branch', 'to_branch',
        'driver', 'vehicle', 'status', 'condition_status', 'received_by', 'dispatched_at', 'received_at',
    )
    list_filter = ('tenant', 'status', 'condition_status', 'is_return_leg')
    search_fields = ('shipment__tracking_code', 'from_branch__name', 'to_branch__name', 'driver__username', 'received_by__username')


@admin.register(ShipmentEvent)
class ShipmentEventAdmin(ModelAdmin):
    list_display = ('shipment', 'tenant', 'status', 'title', 'location_label', 'create_date')
    list_filter = ('tenant', 'status')
    search_fields = ('shipment__tracking_code', 'title', 'location_label')


class RouteStopInline(TabularInline):
    model = RouteStop
    extra = 0


@admin.register(DeliveryRoute)
class DeliveryRouteAdmin(ModelAdmin):
    list_display = ('code', 'name', 'tenant', 'route_date', 'driver', 'vehicle', 'status', 'is_optimized', 'total_distance_km', 'estimated_duration_min')
    list_filter = ('tenant', 'status', 'is_optimized', 'route_date')
    search_fields = ('code', 'name')
    inlines = [RouteStopInline]


class InvoiceAuditLogInline(TabularInline):
    model = InvoiceAuditLog
    extra = 0
    can_delete = False
    readonly_fields = ('action', 'actor_name', 'reason', 'summary', 'create_date')


@admin.register(Invoice)
class InvoiceAdmin(ModelAdmin):
    list_display = (
        'invoice_number', 'control_number', 'tenant', 'branch', 'shipment',
        'client_name', 'state', 'payment_method', 'total_usd', 'total_bs', 'create_date',
    )
    list_filter = ('tenant', 'branch', 'state', 'payment_method', 'create_date')
    search_fields = ('invoice_number', 'control_number', 'client_name', 'client_document', 'shipment__tracking_code')
    readonly_fields = ('invoice_number', 'control_number', 'create_date', 'write_date', 'paid_at', 'cancelled_at', 'history_invoice')
    inlines = [InvoiceAuditLogInline]

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(InvoiceAuditLog)
class InvoiceAuditLogAdmin(ModelAdmin):
    list_display = ('invoice', 'action', 'actor_name', 'reason', 'create_date')
    list_filter = ('tenant', 'action', 'create_date')
    search_fields = ('invoice__invoice_number', 'actor_name', 'reason', 'summary')
    readonly_fields = ('invoice', 'action', 'actor', 'actor_name', 'reason', 'changes_json', 'summary', 'create_date')

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
