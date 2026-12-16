from django.contrib import admin
from unfold.admin import ModelAdmin
from logistics.models import Branch, TariffRule, Vehicle, Sequence, ExchangeRate


@admin.register(Branch)
class BranchAdmin(ModelAdmin):
    list_display = ('name', 'code', 'branch_level', 'is_collection_center', 'region', 'parent_hub', 'branch_type', 'city', 'active')
    list_filter = ('tenant', 'branch_level', 'is_collection_center', 'region', 'branch_type', 'active')
    search_fields = ('name', 'code', 'city', 'state', 'address')


@admin.register(TariffRule)
class TariffRuleAdmin(ModelAdmin):
    list_display = ('name', 'tenant', 'service_level', 'base_price', 'price_per_km', 'price_per_kg', 'min_price', 'is_default', 'active')
    list_filter = ('tenant', 'service_level', 'active', 'is_default')
    search_fields = ('name',)


@admin.register(Vehicle)
class VehicleAdmin(ModelAdmin):
    list_display = ('vehicle_code', 'plate', 'brand_model', 'tenant', 'vehicle_type', 'max_capacity_kg', 'assigned_driver', 'status', 'active')
    list_filter = ('tenant', 'vehicle_type', 'status', 'active')
    search_fields = ('vehicle_code', 'plate', 'brand_model')


@admin.register(Sequence)
class SequenceAdmin(ModelAdmin):
    list_display = ('tenant', 'code', 'name', 'prefix', 'padding', 'next_number')
    list_filter = ('tenant',)
    search_fields = ('code', 'name', 'prefix')


@admin.register(ExchangeRate)
class ExchangeRateAdmin(ModelAdmin):
    list_display = ('currency_code', 'rate_date', 'rate', 'source', 'active', 'write_date')
    list_filter = ('currency_code', 'active', 'rate_date')
    search_fields = ('source',)
