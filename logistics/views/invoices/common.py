import json
from decimal import Decimal
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q, Sum
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from logistics.decorators import requires_functionality, tenant_required
from logistics.models import Branch, Invoice, InvoicePayment, Shipment, User
from logistics.services.invoicing import (
    cancel_invoice_with_audit,
    mark_invoice_paid,
    process_invoice_payments,
    reissue_invoice_from_cancelled,
    update_invoice_with_audit,
)
from logistics.services.pdf_invoice import generate_invoice_pdf
def _invoice_allowed_for_user(user, invoice) -> bool:
    """
    Branch privacy enforcement for fiscal invoices:
    SuperAdmin sees all tenant invoices; branch-bound employees (Gerente / Taquilla)
    only see invoices where their branch is the issuing branch or involved in the shipment.
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_super_admin or not user.branch_id:
        return True
    ship = invoice.shipment
    return user.branch_id in (
        invoice.branch_id,
        ship.origin_branch_id if ship else None,
        ship.destination_branch_id if ship else None,
        ship.current_branch_id if ship else None,
    )
