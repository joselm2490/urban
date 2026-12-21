from decimal import Decimal
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from logistics.models import Branch, DispatchManifest, Shipment, ShipmentEvent, ShipmentLeg, ShipmentPiece
from logistics.utils.audit_utils import append_history_log


def can_confirm_warehouse_custody(user) -> bool:
    """
    Only a Warehouse Custodian ('warehouse'), Branch Manager ('company_admin'),
    or SaaS Super Admin can inspect and confirm physical arrival at a branch.
    Drivers ('driver') and Counter Clerks ('dispatcher') NEVER can.
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_super_admin:
        return True
    return user.role in ('warehouse', 'company_admin')


def recommend_next_hop_for_shipment(current_branch: Branch, destination_branch: Branch) -> dict:
    """
    Use multi-leg Hub & Spoke corridor planner (plus 60km secondary rule) to suggest
    the immediate next branch hop from `current_branch` toward `destination_branch`.
    """
    if not current_branch or not destination_branch or current_branch.id == destination_branch.id:
        return {'next_hop': None, 'reason': 'El paquete ya se encuentra en su oficina destino.'}

    eval_info = current_branch.evaluate_hub_and_spoke_route(destination_branch)
    # Also check multi-leg relay corridor across Distribution Centers (e.g. Valencia -> Barquisimeto -> Maracaibo)
    try:
        from logistics.services.pricing import plan_multi_leg_hub_route
        plan = plan_multi_leg_hub_route(current_branch, destination_branch)
        legs = plan.get('legs') or []
        if legs:
            first_to_id = legs[0].get('to_id')
            if first_to_id and first_to_id != current_branch.id:
                hop = Branch.all_objects.filter(pk=first_to_id, active=True).first()
                if hop:
                    allowed, _ = current_branch.validate_dispatch_target(hop)
                    if allowed:
                        return {
                            'next_hop': hop,
                            'reason': plan.get('summary') or eval_info.get('reason', ''),
                        }
    except Exception:
        pass
    return eval_info
