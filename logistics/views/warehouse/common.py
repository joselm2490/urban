from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from logistics.decorators import requires_functionality, tenant_required
from logistics.models import Branch, DispatchManifest, Shipment, ShipmentLeg, User, Vehicle
from logistics.services.custody import (
    create_dispatch_manifest,
    dispatch_shipment_leg,
    recommend_next_hop_for_shipment,
    warehouse_inspect_and_receive,
    warehouse_receive_manifest,
)
def _resolve_warehouse_branch(request, branch_pk=None):
    """
    Resolve the active branch for the Warehouse portal:
    - Branch-bound employees ('warehouse', 'company_admin') are strictly locked to `request.user.branch`.
    - Super Admins can inspect any active branch via `branch_pk` or `?branch=`.
    """
    user = request.user
    if not user.is_super_admin and user.branch_id:
        branch = get_object_or_404(Branch.objects.select_related('parent_hub'), pk=user.branch_id)
        if branch_pk and int(branch_pk) != branch.id:
            messages.warning(
                request,
                f"Tu cuenta de Depósito pertenece a {branch.name}. Solo puedes recibir y despachar en tu sucursal asignada.",
            )
        return branch

    chosen_id = branch_pk or request.GET.get('branch') or user.branch_id
    if chosen_id and str(chosen_id).isdigit():
        b = Branch.objects.select_related('parent_hub').filter(pk=int(chosen_id), active=True).first()
        if b:
            return b
    return Branch.objects.select_related('parent_hub').filter(active=True).order_by('-is_hub', 'id').first()
