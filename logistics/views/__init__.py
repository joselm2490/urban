from .auth import CustomLoginView, demo_quick_login_view
from .dashboard import dashboard_view
from .tenants import tenant_list_view, tenant_create_view, tenant_update_view, tenant_switch_view, company_config_view
from .branches import (
    branch_list_view,
    branch_affiliates_view,
    branch_create_view,
    branch_update_view,
    api_nearest_branch,
    my_branch_redirect_view,
    branch_portal_view,
    branch_hierarchies_view,
    branch_receive_shipment_view,
    branch_dispatch_shipment_view,
    branch_deliver_shipment_view,
    branch_add_driver_view,
    branch_add_vehicle_view,
)
from .warehouse import (
    warehouse_portal_view,
    warehouse_inspect_shipment_view,
    warehouse_dispatch_leg_view,
    warehouse_create_manifest_view,
    warehouse_receive_manifest_view,
)
from .tariffs import tariff_list_view, tariff_create_view, tariff_update_view
from .vehicles import vehicle_list_view, vehicle_create_view, vehicle_update_view
from .users import (
    user_list_view,
    user_create_view,
    user_update_view,
    functionality_config_list,
    api_user_functionalities,
)
from .shipments import (
    shipment_list_view,
    shipment_export_csv_view,
    shipment_create_view,
    shipment_edit_view,
    shipment_detail_view,
    shipment_label_pdf_view,
    api_quote_shipment,
    api_update_shipment_status,
    api_scan_shipment_piece_view,
    api_shipment_detail_json,
    api_deliver_shipment_counter,
)
from .invoices import (
    invoice_list_view,
    invoice_export_csv_view,
    invoice_detail_view,
    invoice_edit_view,
    invoice_pdf_view,
    invoice_cancel_view,
    invoice_pay_view,
    invoice_reissue_view,
    api_invoice_payment_info_view,
    api_check_payment_reference_view,
    api_process_invoice_payment_view,
    api_invoice_detail_json,
    payment_list_view,
    payment_export_csv_view,
    api_payment_detail_json,
)
from .clients import (
    client_list_view,
    client_create_view,
    client_edit_view,
    api_client_detail_json,
    api_client_save,
    api_client_search,
    api_client_check_document,
)
from .routes import (
    route_list_view,
    route_create_view,
    route_detail_view,
    api_optimize_route_tsp,
    api_start_route,
    api_cancel_route,
)
from .driver import (
    driver_dashboard_view,
    driver_pwa_manifest_view,
    driver_pwa_sw_view,
    driver_report_arrival_view,
    driver_confirm_manifest_view,
    driver_arrive_manifest_view,
    api_driver_confirm_delivery,
    api_driver_update_position,
)
from .tracking import (
    public_tracking_search_view,
    public_tracking_detail_view,
    api_tracking_snapshot,
    api_tracking_sse,
    api_tracking_simulate_step,
)
from .public_portal import (
    public_home_view,
    public_price_calculator_view,
    api_public_quote,
    public_office_locator_view,
    api_public_offices,
    api_sync_exchange_rate,
)

__all__ = [
    'CustomLoginView', 'demo_quick_login_view',
    'dashboard_view',
    'tenant_list_view', 'tenant_create_view', 'tenant_update_view', 'tenant_switch_view', 'company_config_view',
    'branch_list_view', 'branch_affiliates_view', 'branch_create_view', 'branch_update_view', 'api_nearest_branch',
    'my_branch_redirect_view', 'branch_portal_view',
    'branch_receive_shipment_view', 'branch_dispatch_shipment_view', 'branch_deliver_shipment_view',
    'branch_add_driver_view', 'branch_add_vehicle_view',
    'warehouse_portal_view', 'warehouse_inspect_shipment_view', 'warehouse_dispatch_leg_view',
    'warehouse_create_manifest_view', 'warehouse_receive_manifest_view',
    'tariff_list_view', 'tariff_create_view', 'tariff_update_view',
    'vehicle_list_view', 'vehicle_create_view', 'vehicle_update_view',
    'user_list_view', 'user_create_view', 'user_update_view',
    'functionality_config_list', 'api_user_functionalities',
    'shipment_list_view', 'shipment_create_view', 'shipment_edit_view', 'shipment_detail_view', 'shipment_label_pdf_view',
    'api_quote_shipment', 'api_update_shipment_status', 'api_scan_shipment_piece_view',
    'invoice_list_view', 'invoice_detail_view', 'invoice_edit_view', 'invoice_pdf_view',
    'invoice_cancel_view', 'invoice_pay_view', 'invoice_reissue_view', 'api_invoice_detail_json',
    'payment_list_view', 'api_payment_detail_json',
    'client_list_view', 'client_create_view', 'client_edit_view', 'api_client_detail_json', 'api_client_save', 'api_client_search', 'api_client_check_document',
    'route_list_view', 'route_create_view', 'route_detail_view', 'api_optimize_route_tsp', 'api_start_route', 'api_cancel_route',
    'driver_dashboard_view', 'driver_pwa_manifest_view', 'driver_pwa_sw_view', 'driver_report_arrival_view',
    'driver_confirm_manifest_view', 'driver_arrive_manifest_view',
    'api_driver_confirm_delivery', 'api_driver_update_position',
    'public_tracking_search_view', 'public_tracking_detail_view', 'api_tracking_snapshot',
    'api_tracking_sse', 'api_tracking_simulate_step',
]
