from django.urls import path
from logistics import views

urlpatterns = [
    path('panel/', views.dashboard_view, name='dashboard'),
    path('saas/tenants/', views.tenant_list_view, name='saas_tenants'),
    path('saas/tenants/new/', views.tenant_create_view, name='saas_tenant_create'),
    path('saas/tenants/<int:pk>/edit/', views.tenant_update_view, name='saas_tenant_edit'),
    path('saas/switch-tenant/', views.tenant_switch_view, name='saas_switch_tenant'),
    path('saas/company-config/', views.company_config_view, name='company_config'),

    path('tariffs/', views.tariff_list_view, name='tariff_list'),
    path('tariffs/new/', views.tariff_create_view, name='tariff_create'),
    path('tariffs/<int:pk>/edit/', views.tariff_update_view, name='tariff_edit'),

    path('vehicles/', views.vehicle_list_view, name='vehicle_list'),
    path('vehicles/new/', views.vehicle_create_view, name='vehicle_create'),
    path('vehicles/<int:pk>/edit/', views.vehicle_update_view, name='vehicle_edit'),

    path('users/', views.user_list_view, name='user_list'),
    path('users/new/', views.user_create_view, name='user_create'),
    path('users/<int:pk>/edit/', views.user_update_view, name='user_edit'),
    path('configuracion-funcionalidades/', views.functionality_config_list, name='functionality_config_list'),
    path('users/api/<int:pk>/functionalities/', views.api_user_functionalities, name='api_user_functionalities'),
]
