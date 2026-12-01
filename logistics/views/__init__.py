from .auth import CustomLoginView, demo_quick_login_view
from .dashboard import dashboard_view
from .tenants import tenant_list_view, tenant_create_view, tenant_update_view, tenant_switch_view
from .branches import branch_list_view, branch_create_view, branch_update_view, api_nearest_branch
from .tariffs import tariff_list_view, tariff_create_view, tariff_update_view
from .vehicles import vehicle_list_view, vehicle_create_view, vehicle_update_view
from .users import user_list_view, user_create_view, user_update_view
from .shipments import (
    shipment_list_view,
    shipment_create_view,
    shipment_detail_view,
    shipment_label_pdf_view,
    api_quote_shipment,
    api_update_shipment_status,
)
from .routes import (
    route_list_view,
    route_create_view,
    route_detail_view,
    api_optimize_route_tsp,
    api_start_route,
)
from .driver import (
    driver_dashboard_view,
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
    'tenant_list_view', 'tenant_create_view', 'tenant_update_view', 'tenant_switch_view',
    'branch_list_view', 'branch_create_view', 'branch_update_view', 'api_nearest_branch',
    'tariff_list_view', 'tariff_create_view', 'tariff_update_view',
    'vehicle_list_view', 'vehicle_create_view', 'vehicle_update_view',
    'user_list_view', 'user_create_view', 'user_update_view',
    'shipment_list_view', 'shipment_create_view', 'shipment_detail_view', 'shipment_label_pdf_view',
    'api_quote_shipment', 'api_update_shipment_status',
    'route_list_view', 'route_create_view', 'route_detail_view', 'api_optimize_route_tsp', 'api_start_route',
    'driver_dashboard_view', 'api_driver_confirm_delivery', 'api_driver_update_position',
    'public_tracking_search_view', 'public_tracking_detail_view', 'api_tracking_snapshot',
    'api_tracking_sse', 'api_tracking_simulate_step',
]
