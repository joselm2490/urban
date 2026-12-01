from django.contrib import admin
from unfold.admin import ModelAdmin
from logistics.models import SubscriptionPlan, Organization


@admin.register(SubscriptionPlan)
class SubscriptionPlanAdmin(ModelAdmin):
    list_display = ('name', 'code', 'monthly_price', 'max_branches', 'max_vehicles', 'max_monthly_shipments', 'includes_tsp_optimization', 'active')
    list_filter = ('active', 'includes_tsp_optimization')
    search_fields = ('name', 'code')


@admin.register(Organization)
class OrganizationAdmin(ModelAdmin):
    list_display = ('name', 'code_prefix', 'rif', 'plan', 'email', 'active', 'create_date')
    list_filter = ('active', 'plan')
    search_fields = ('name', 'code_prefix', 'rif', 'email')
    prepopulated_fields = {'slug': ('name',)}
