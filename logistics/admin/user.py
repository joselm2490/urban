from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from unfold.admin import ModelAdmin
from logistics.models import User, FunctionalityGroup, Functionality


@admin.register(User)
class UserAdmin(BaseUserAdmin, ModelAdmin):
    list_display = ('username', 'display_name', 'email', 'tenant', 'role', 'branch', 'is_active')
    list_filter = ('role', 'tenant', 'is_active', 'is_superuser')
    search_fields = ('username', 'first_name', 'last_name', 'email', 'phone')
    fieldsets = BaseUserAdmin.fieldsets + (
        ('Multi-Tenant & Logística', {
            'fields': ('tenant', 'role', 'phone', 'branch', 'functionalities', 'must_change_password'),
        }),
    )


@admin.register(FunctionalityGroup)
class FunctionalityGroupAdmin(ModelAdmin):
    list_display = ('name', 'order')


@admin.register(Functionality)
class FunctionalityAdmin(ModelAdmin):
    list_display = ('name', 'codename', 'group')
    list_filter = ('group',)
    search_fields = ('name', 'codename')
