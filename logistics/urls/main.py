from django.urls import path
from logistics import views

app_name = 'logistics'

urlpatterns = [
    # Public ZOOM-style Landing Page (No Login Required)
    path('', views.public_home_view, name='public_home'),

    # Internal Dashboard (Role-Aware)
    path('panel/', views.dashboard_view, name='dashboard'),

    # Super Admin SaaS Management
    path('saas/tenants/', views.tenant_list_view, name='saas_tenants'),
    path('saas/tenants/new/', views.tenant_create_view, name='saas_tenant_create'),
    path('saas/tenants/<int:pk>/edit/', views.tenant_update_view, name='saas_tenant_edit'),
    path('saas/switch-tenant/', views.tenant_switch_view, name='saas_switch_tenant'),
    path('saas/company-config/', views.company_config_view, name='company_config'),

    # Company Admin & Per-Branch Operational System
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

    # Warehouse Custodian (Depositario / Depósito): Physical Inspection, Custody & Transshipment
    path('deposito/', views.warehouse_portal_view, name='warehouse_portal'),
    path('deposito/<int:pk>/', views.warehouse_portal_view, name='warehouse_branch_portal'),
    path('deposito/<int:pk>/inspeccionar/', views.warehouse_inspect_shipment_view, name='warehouse_inspect_shipment'),
    path('deposito/<int:pk>/despachar/<int:shipment_pk>/', views.warehouse_dispatch_leg_view, name='warehouse_dispatch_leg'),
    path('deposito/<int:pk>/manifiestos/crear/', views.warehouse_create_manifest_view, name='warehouse_create_manifest'),
    path('deposito/<int:pk>/manifiestos/<int:manifest_pk>/recibir/', views.warehouse_receive_manifest_view, name='warehouse_receive_manifest'),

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

    # Dispatcher: Shipments & Dynamic Quote & PDF/QR Labels
    path('shipments/', views.shipment_list_view, name='shipment_list'),
    path('shipments/new/', views.shipment_create_view, name='shipment_create'),
    path('shipments/<int:pk>/', views.shipment_detail_view, name='shipment_detail'),
    path('shipments/<int:pk>/edit/', views.shipment_edit_view, name='shipment_edit'),
    path('shipments/<int:pk>/label.pdf', views.shipment_label_pdf_view, name='shipment_label_pdf'),
    path('api/shipments/quote/', views.api_quote_shipment, name='api_quote_shipment'),
    path('api/shipments/<int:pk>/status/', views.api_update_shipment_status, name='api_update_shipment_status'),
    path('api/shipments/<int:pk>/scan-piece/', views.api_scan_shipment_piece_view, name='api_scan_shipment_piece'),
    path('api/shipments/<int:pk>/detail/', views.api_shipment_detail_json, name='api_shipment_detail_json'),

    # Fiscal Invoices (No-Delete, Annul with Reason, Edit with Full Audit Trail, PDF)
    path('invoices/', views.invoice_list_view, name='invoice_list'),
    path('invoices/<int:pk>/', views.invoice_detail_view, name='invoice_detail'),
    path('invoices/<int:pk>/edit/', views.invoice_edit_view, name='invoice_edit'),
    path('invoices/<int:pk>/pdf/', views.invoice_pdf_view, name='invoice_pdf'),
    path('invoices/<int:pk>/cancel/', views.invoice_cancel_view, name='invoice_cancel'),
    path('invoices/<int:pk>/pay/', views.invoice_pay_view, name='invoice_pay'),
    path('invoices/<int:pk>/payment-info/', views.api_invoice_payment_info_view, name='api_invoice_payment_info'),
    path('invoices/<int:pk>/process-payment/', views.api_process_invoice_payment_view, name='api_process_invoice_payment'),
    path('api/invoices/<int:pk>/detail/', views.api_invoice_detail_json, name='api_invoice_detail_json'),
    path('payments/', views.payment_list_view, name='payment_list'),
    path('api/payments/<int:pk>/detail/', views.api_payment_detail_json, name='api_payment_detail_json'),

    # Clients Directory
    path('clients/', views.client_list_view, name='client_list'),
    path('clients/new/', views.client_create_view, name='client_create'),
    path('clients/<int:pk>/edit/', views.client_edit_view, name='client_edit'),
    path('api/clients/<int:pk>/detail/', views.api_client_detail_json, name='api_client_detail_json'),
    path('api/clients/save/', views.api_client_save, name='api_client_save'),
    path('api/clients/search/', views.api_client_search, name='api_client_search'),
    path('api/clients/check-document/', views.api_client_check_document, name='api_client_check_document'),
    path('invoices/payments/check-reference/', views.api_check_payment_reference_view, name='api_check_payment_reference'),
    path('invoices/<int:pk>/reissue/', views.invoice_reissue_view, name='invoice_reissue'),

    # Dispatcher: Multi-Stop Routes & OSRM TSP Optimization
    path('routes/', views.route_list_view, name='route_list'),
    path('routes/new/', views.route_create_view, name='route_create'),
    path('routes/<int:pk>/', views.route_detail_view, name='route_detail'),
    path('api/routes/<int:pk>/optimize/', views.api_optimize_route_tsp, name='api_optimize_route_tsp'),
    path('api/routes/<int:pk>/start/', views.api_start_route, name='api_start_route'),
    path('api/routes/<int:pk>/cancel/', views.api_cancel_route, name='api_cancel_route'),

    # Driver Mobile View & Proof of Delivery
    path('driver/', views.driver_dashboard_view, name='driver_dashboard'),
    path('driver/shipments/<int:pk>/arrive/', views.driver_report_arrival_view, name='driver_report_arrival'),
    path('driver/manifests/<int:pk>/confirm/', views.driver_confirm_manifest_view, name='driver_confirm_manifest'),
    path('driver/manifests/<int:pk>/arrive/', views.driver_arrive_manifest_view, name='driver_arrive_manifest'),
    path('api/driver/shipments/<int:pk>/deliver/', views.api_driver_confirm_delivery, name='api_driver_confirm_delivery'),
    path('api/driver/shipments/<int:pk>/position/', views.api_driver_update_position, name='api_driver_update_position'),

    # Public Tracking Portal (No Login Required) + SSE + Live Simulator
    path('track/', views.public_tracking_search_view, name='public_tracking_search'),
    path('track/<str:tracking_code>/', views.public_tracking_detail_view, name='public_tracking_detail'),
    path('api/track/<str:tracking_code>/', views.api_tracking_snapshot, name='api_tracking_snapshot'),
    path('api/track/<str:tracking_code>/stream/', views.api_tracking_sse, name='api_tracking_sse'),
    path('api/track/<str:tracking_code>/simulate-step/', views.api_tracking_simulate_step, name='api_tracking_simulate_step'),

    # Public ZOOM-style Price Calculator & Office Locator (No Login Required)
    path('cotizador/', views.public_price_calculator_view, name='public_price_calculator'),
    path('api/public/quote/', views.api_public_quote, name='api_public_quote'),
    path('oficinas/', views.public_office_locator_view, name='public_office_locator'),
    path('api/public/offices/', views.api_public_offices, name='api_public_offices'),
    path('api/exchange-rate/sync/', views.api_sync_exchange_rate, name='api_sync_exchange_rate'),
]
