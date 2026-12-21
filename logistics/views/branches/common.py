from datetime import timedelta
from decimal import Decimal
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncDate
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from logistics.decorators import requires_functionality, tenant_required
from logistics.forms import BranchForm
from logistics.models import Branch, DeliveryRoute, Invoice, Shipment, ShipmentEvent, User, Vehicle
from logistics.services.pricing import find_nearest_branch
from logistics.utils.audit_utils import append_history_log
from logistics.utils.decimal_utils import q2
def _is_branch_restricted_employee(user) -> bool:
    """True when a non-superadmin user (Gerente or Taquilla) is bound to a specific branch."""
    return bool(
        user
        and user.is_authenticated
        and not user.is_super_admin
        and user.role in ('company_admin', 'dispatcher')
        and user.branch_id
    )
def _enforce_branch_access(request, branch):
    """Ensure a branch-bound dispatcher can only operate inside their own assigned branch."""
    if _is_branch_restricted_employee(request.user) and request.user.branch_id != branch.id:
        messages.warning(
            request,
            f"Tu cuenta pertenece a {request.user.branch.name}. Solo puedes operar en tu sucursal asignada.",
        )
        return redirect('logistics:branch_portal', pk=request.user.branch_id)
    return None
