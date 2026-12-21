from django.urls import path
from logistics import views

urlpatterns = [
    path('routes/', views.route_list_view, name='route_list'),
    path('routes/new/', views.route_create_view, name='route_create'),
    path('routes/<int:pk>/', views.route_detail_view, name='route_detail'),
    path('api/routes/<int:pk>/optimize/', views.api_optimize_route_tsp, name='api_optimize_route_tsp'),
    path('api/routes/<int:pk>/start/', views.api_start_route, name='api_start_route'),
    path('api/routes/<int:pk>/cancel/', views.api_cancel_route, name='api_cancel_route'),

    path('driver/', views.driver_dashboard_view, name='driver_dashboard'),
    path('driver/manifest.json', views.driver_pwa_manifest_view, name='driver_pwa_manifest'),
    path('driver/sw.js', views.driver_pwa_sw_view, name='driver_pwa_sw'),
    path('driver/shipments/<int:pk>/arrive/', views.driver_report_arrival_view, name='driver_report_arrival'),
    path('driver/manifests/<int:pk>/confirm/', views.driver_confirm_manifest_view, name='driver_confirm_manifest'),
    path('driver/manifests/<int:pk>/arrive/', views.driver_arrive_manifest_view, name='driver_arrive_manifest'),
    path('api/driver/shipments/<int:pk>/deliver/', views.api_driver_confirm_delivery, name='api_driver_confirm_delivery'),
    path('api/driver/shipments/<int:pk>/position/', views.api_driver_update_position, name='api_driver_update_position'),
]
