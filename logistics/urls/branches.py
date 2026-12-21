from django.urls import path
from logistics import views

urlpatterns = [
    path('mi-sucursal/', views.my_branch_redirect_view, name='my_branch'),
    path('branches/', views.branch_list_view, name='branch_list'),
    path('branches/hierarchies/', views.branch_hierarchies_view, name='branch_hierarchies'),
    path('branches/affiliates/', views.branch_affiliates_view, name='branch_affiliates'),
    path('branches/new/', views.branch_create_view, name='branch_create'),
    path('branches/<int:pk>/edit/', views.branch_update_view, name='branch_edit'),
    path('branches/<int:pk>/panel/', views.branch_portal_view, name='branch_portal'),
    path('branches/<int:pk>/receive/', views.branch_receive_shipment_view, name='branch_receive_shipment'),
    path('branches/<int:pk>/dispatch/<int:shipment_pk>/', views.branch_dispatch_shipment_view, name='branch_dispatch_shipment'),
    path('branches/<int:pk>/deliver/<int:shipment_pk>/', views.branch_deliver_shipment_view, name='branch_deliver_shipment'),
    path('branches/<int:pk>/drivers/add/', views.branch_add_driver_view, name='branch_add_driver'),
    path('branches/<int:pk>/vehicles/add/', views.branch_add_vehicle_view, name='branch_add_vehicle'),
    path('api/branches/nearest/', views.api_nearest_branch, name='api_nearest_branch'),

    path('deposito/', views.warehouse_portal_view, name='warehouse_portal'),
    path('deposito/<int:pk>/', views.warehouse_portal_view, name='warehouse_branch_portal'),
    path('deposito/<int:pk>/inspeccionar/', views.warehouse_inspect_shipment_view, name='warehouse_inspect_shipment'),
    path('deposito/<int:pk>/despachar/<int:shipment_pk>/', views.warehouse_dispatch_leg_view, name='warehouse_dispatch_leg'),
    path('deposito/<int:pk>/manifiestos/crear/', views.warehouse_create_manifest_view, name='warehouse_create_manifest'),
    path('deposito/<int:pk>/manifiestos/<int:manifest_pk>/recibir/', views.warehouse_receive_manifest_view, name='warehouse_receive_manifest'),
]
