"""Centralized branch scoping and canonical status filtering helpers."""
from django.db.models import Q


def user_branch_scope_id(user):
    """Return the branch_id that restricts `user`, or None if global/superadmin."""
    if not user or not getattr(user, 'is_authenticated', False):
        return None
    if getattr(user, 'is_super_admin', False):
        return None
    return getattr(user, 'branch_id', None)


def scope_shipments_for_user(qs, user):
    """Scope a Shipment queryset to the user's branch when applicable."""
    bid = user_branch_scope_id(user)
    if not bid:
        return qs
    return qs.filter(
        Q(origin_branch_id=bid)
        | Q(destination_branch_id=bid)
        | Q(current_branch_id=bid)
    )


def scope_invoices_for_user(qs, user):
    """Scope an Invoice queryset to the user's branch when applicable."""
    bid = user_branch_scope_id(user)
    if not bid:
        return qs
    return qs.filter(
        Q(branch_id=bid)
        | Q(shipment__origin_branch_id=bid)
        | Q(shipment__destination_branch_id=bid)
        | Q(shipment__current_branch_id=bid)
    )


def scope_payments_for_user(qs, user):
    """Scope an InvoicePayment queryset to the user's branch when applicable."""
    bid = user_branch_scope_id(user)
    if not bid:
        return qs
    return qs.filter(
        Q(invoice__branch_id=bid)
        | Q(invoice__shipment__origin_branch_id=bid)
        | Q(invoice__shipment__destination_branch_id=bid)
    )


def scope_routes_for_user(qs, user):
    """Scope a DeliveryRoute queryset to the user's branch when applicable."""
    bid = user_branch_scope_id(user)
    if not bid:
        return qs
    return qs.filter(
        Q(origin_branch_id=bid)
        | Q(stops__shipment__origin_branch_id=bid)
        | Q(stops__shipment__destination_branch_id=bid)
    ).distinct()


def scope_branches_for_user(qs, user):
    """Scope a Branch queryset to the user's branch when applicable."""
    bid = user_branch_scope_id(user)
    if not bid:
        return qs
    return qs.filter(id=bid)


CANONICAL_SHIPMENT_STATUS_MAP = {
    'in_transit': ['in_transit', 'out_for_delivery'],
    'returned_to_origin': ['returned_to_origin', 'damaged_return'],
}


def filter_shipments_by_status(qs, status_filter: str):
    """Apply canonical shipment status filter collapsing legacy aliases."""
    code = (status_filter or '').strip()
    if not code:
        return qs
    mapped = CANONICAL_SHIPMENT_STATUS_MAP.get(code)
    if mapped:
        return qs.filter(status__in=mapped)
    return qs.filter(status=code)
