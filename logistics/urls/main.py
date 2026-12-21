from .branches import urlpatterns as branches_urlpatterns
from .core import urlpatterns as core_urlpatterns
from .invoices import urlpatterns as invoices_urlpatterns
from .public import urlpatterns as public_urlpatterns
from .routes import urlpatterns as routes_urlpatterns
from .shipments import urlpatterns as shipments_urlpatterns

app_name = 'logistics'

urlpatterns = [
    *public_urlpatterns,
    *core_urlpatterns,
    *branches_urlpatterns,
    *shipments_urlpatterns,
    *invoices_urlpatterns,
    *routes_urlpatterns,
]
