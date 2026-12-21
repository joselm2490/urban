import json
from datetime import timedelta
from decimal import Decimal
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from logistics.utils.geo import GeoPoint as Point
from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from logistics.decorators import requires_functionality, tenant_required
from logistics.models import Branch, Invoice, InvoicePayment, Shipment, ShipmentEvent, ShipmentPiece, TariffRule, User, Vehicle
from logistics.services.invoicing import create_invoice_for_shipment, process_invoice_payments, sync_invoice_from_shipment
from logistics.services.pdf_label import generate_shipping_label_pdf
from logistics.services.pricing import plan_multi_leg_hub_route, quote_shipment, validate_declared_value
from logistics.utils.audit_utils import append_history_log
from logistics.utils.decimal_utils import q2
def _shipment_involves_user_branch(user, shipment) -> bool:
    """
    Branch privacy rule: a branch-bound employee (Gerente / Taquilla / Conductor) can ONLY access
    shipments where their branch is involved (origin, destination, or current relay custody),
    or assigned directly to them as driver.
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_super_admin or not user.branch_id:
        return True
    if user.role == 'driver' and shipment.assigned_driver_id == user.id:
        return True
    return user.branch_id in (
        shipment.origin_branch_id,
        shipment.destination_branch_id,
        shipment.current_branch_id,
        shipment.target_branch_id,
    )
