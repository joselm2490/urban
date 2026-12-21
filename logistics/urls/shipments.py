from django.urls import path
from logistics import views

urlpatterns = [
    path('shipments/', views.shipment_list_view, name='shipment_list'),
    path('shipments/export/csv/', views.shipment_export_csv_view, name='shipment_export_csv'),
    path('shipments/new/', views.shipment_create_view, name='shipment_create'),
    path('shipments/<int:pk>/', views.shipment_detail_view, name='shipment_detail'),
    path('shipments/<int:pk>/edit/', views.shipment_edit_view, name='shipment_edit'),
    path('shipments/<int:pk>/label.pdf', views.shipment_label_pdf_view, name='shipment_label_pdf'),
    path('api/shipments/quote/', views.api_quote_shipment, name='api_quote_shipment'),
    path('api/shipments/<int:pk>/status/', views.api_update_shipment_status, name='api_update_shipment_status'),
    path('api/shipments/<int:pk>/scan-piece/', views.api_scan_shipment_piece_view, name='api_scan_shipment_piece'),
    path('api/shipments/<int:pk>/detail/', views.api_shipment_detail_json, name='api_shipment_detail_json'),
    path('api/shipments/<int:pk>/deliver-counter/', views.api_deliver_shipment_counter, name='api_deliver_shipment_counter'),

    path('clients/', views.client_list_view, name='client_list'),
    path('clients/new/', views.client_create_view, name='client_create'),
    path('clients/<int:pk>/edit/', views.client_edit_view, name='client_edit'),
    path('api/clients/<int:pk>/detail/', views.api_client_detail_json, name='api_client_detail_json'),
    path('api/clients/save/', views.api_client_save, name='api_client_save'),
    path('api/clients/search/', views.api_client_search, name='api_client_search'),
    path('api/clients/check-document/', views.api_client_check_document, name='api_client_check_document'),
]
