from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from unfold.admin import ModelAdmin
from logistics.models import User, FunctionalityGroup, Functionality
from logistics.services.permissions import build_functionalities_history_entry


@admin.register(User)
class UserAdmin(BaseUserAdmin, ModelAdmin):
    list_display = ('worker_code', 'username', 'display_name', 'email', 'tenant', 'role', 'branch', 'is_active')
    list_filter = ('role', 'tenant', 'is_active', 'is_superuser')
    search_fields = ('worker_code', 'username', 'first_name', 'last_name', 'email', 'phone')
    filter_horizontal = ('groups', 'user_permissions', 'functionalities')
    readonly_fields = ('functionalities_history',)
    fieldsets = BaseUserAdmin.fieldsets + (
        ('Multi-Tenant & Logística', {
            'fields': (
                'worker_code',
                'tenant',
                'role',
                'phone',
                'branch',
                'functionalities',
                'functionalities_history',
                'must_change_password',
            ),
        }),
    )

    def save_related(self, request, form, formsets, change):
        obj = form.instance
        old_funcs = set(obj.functionalities.values_list('name', flat=True)) if obj.pk else set()
        super().save_related(request, form, formsets, change)
        new_funcs = set(obj.functionalities.values_list('name', flat=True))
        added = new_funcs - old_funcs
        removed = old_funcs - new_funcs
        if added or removed:
            entry = build_functionalities_history_entry(added, removed, request.user.username)
            obj.functionalities_history = entry + (obj.functionalities_history or '')
            obj.save(update_fields=['functionalities_history'])


@admin.register(FunctionalityGroup)
class FunctionalityGroupAdmin(ModelAdmin):
    list_display = ('name', 'order')


@admin.register(Functionality)
class FunctionalityAdmin(ModelAdmin):
    list_display = ('name', 'codename', 'group')
    list_filter = ('group',)
    search_fields = ('name', 'codename')
