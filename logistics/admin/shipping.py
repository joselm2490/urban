from django.contrib import admin
from unfold.admin import ModelAdmin, TabularInline
from logistics.models import Shipment, ShipmentEvent, DeliveryRoute, RouteStop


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
    inlines = [ShipmentEventInline]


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
