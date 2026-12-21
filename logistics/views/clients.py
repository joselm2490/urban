from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from logistics.decorators import ratelimit, requires_functionality, tenant_required
from logistics.models import Client, Invoice, Shipment
from logistics.services.data_hygiene import ensure_data_hygiene_once
from logistics.utils.phone_utils import normalize_ve_phone
from .pagination import paginate_queryset


def _sync_clients_for_tenant(tenant, user=None):
    """Ensure existing Shipment and Invoice parties are represented in Client."""
    if not tenant:
        return
    existing_docs = set(
        Client.all_objects.filter(tenant=tenant).values_list('document', flat=True)
    )
    shipments = Shipment.objects.filter(tenant=tenant).select_related('origin_branch').order_by('-id')[:300]
    for s in shipments:
        s_doc = (s.sender_document or '').strip().upper()
        if s_doc and s_doc not in existing_docs:
            Client.upsert_from_party(
                tenant=tenant,
                document=s_doc,
                name=s.sender_name,
                phone=s.sender_phone,
                branch=s.origin_branch,
                user=user or s.create_by,
            )
            existing_docs.add(s_doc)
        r_doc = (s.recipient_document or '').strip().upper()
        if r_doc and r_doc not in existing_docs:
            Client.upsert_from_party(
                tenant=tenant,
                document=r_doc,
                name=s.recipient_name,
                phone=s.recipient_phone,
                email=s.recipient_email,
                address=s.destination_address,
                branch=s.origin_branch,
                user=user or s.create_by,
            )
            existing_docs.add(r_doc)

    invoices = Invoice.objects.filter(tenant=tenant).select_related('branch').order_by('-id')[:300]
    for inv in invoices:
        c_doc = (inv.client_document or '').strip().upper()
        if c_doc and c_doc not in existing_docs:
            Client.upsert_from_party(
                tenant=tenant,
                document=c_doc,
                name=inv.client_name,
                phone=inv.client_phone,
                address=inv.client_address,
                branch=inv.branch,
                user=user or inv.create_by,
            )
            existing_docs.add(c_doc)


def _build_client_metrics(tenant):
    """Return (ship_counts_by_doc, pending_counts_by_doc) for solvency & volume."""
    ship_counts = {}
    for s_doc, r_doc in Shipment.objects.filter(tenant=tenant).values_list('sender_document', 'recipient_document'):
        sd = (s_doc or '').strip().upper()
        rd = (r_doc or '').strip().upper()
        if sd:
            ship_counts[sd] = ship_counts.get(sd, 0) + 1
        if rd and rd != sd:
            ship_counts[rd] = ship_counts.get(rd, 0) + 1

    pending_counts = {}
    for c_doc in Invoice.objects.filter(tenant=tenant, state='draft').values_list('client_document', flat=True):
        cd = (c_doc or '').strip().upper()
        if cd:
            pending_counts[cd] = pending_counts.get(cd, 0) + 1
    return ship_counts, pending_counts


@login_required
@tenant_required
@requires_functionality('view_shipments,create_shipment,view_invoices')
def client_list_view(request):
    from django.db.utils import ProgrammingError
    try:
        if not Client.all_objects.filter(tenant=request.tenant).exists():
            _sync_clients_for_tenant(request.tenant, request.user)
    except ProgrammingError:
        from django.core.management import call_command
        call_command('migrate', '--noinput')
        _sync_clients_for_tenant(request.tenant, request.user)
    ensure_data_hygiene_once()

    client_type = (request.GET.get('client_type') or '').strip()
    status_filter = (request.GET.get('status') or '').strip()
    solvency_filter = (request.GET.get('solvency') or '').strip()
    q = (request.GET.get('q') or '').strip()

    base_qs = Client.objects.filter(tenant=request.tenant).select_related('branch').order_by('name', '-id')
    if not request.user.is_super_admin and request.user.branch_id:
        # Branch users see clients registered at their branch or involved in their branch shipments
        branch_docs = set()
        for sd, rd in Shipment.objects.filter(
            Q(origin_branch_id=request.user.branch_id) | Q(destination_branch_id=request.user.branch_id)
        ).values_list('sender_document', 'recipient_document'):
            if sd:
                branch_docs.add(sd.strip().upper())
            if rd:
                branch_docs.add(rd.strip().upper())
        base_qs = base_qs.filter(Q(branch_id=request.user.branch_id) | Q(document__in=branch_docs))

    ship_counts, pending_counts = _build_client_metrics(request.tenant)

    all_clients = list(base_qs)
    total_count = len(all_clients)
    natural_count = sum(1 for c in all_clients if c.client_type == 'natural')
    juridico_count = sum(1 for c in all_clients if c.client_type == 'juridico')
    solvent_count = sum(1 for c in all_clients if pending_counts.get(c.document.upper(), 0) == 0)
    pending_total_count = total_count - solvent_count

    filtered = []
    q_low = q.lower()
    for c in all_clients:
        doc_key = (c.document or '').strip().upper()
        c.shipments_count = ship_counts.get(doc_key, 0)
        c.pending_invoices_count = pending_counts.get(doc_key, 0)
        c.is_solvent = c.pending_invoices_count == 0

        if client_type and c.client_type != client_type:
            continue
        if status_filter == 'active' and not c.is_active:
            continue
        if status_filter == 'inactive' and c.is_active:
            continue
        if solvency_filter == 'solvent' and not c.is_solvent:
            continue
        if solvency_filter == 'pending' and c.is_solvent:
            continue
        if q_low:
            haystack = f"{c.name} {c.document} {c.phone} {c.email} {c.address}".lower()
            if q_low not in haystack:
                continue
        filtered.append(c)

    page_obj, per_page = paginate_queryset(request, filtered)

    return render(request, 'clients/client_list.html', {
        'clients': page_obj.object_list,
        'page_obj': page_obj,
        'per_page': per_page,
        'filtered_count': len(filtered),
        'total_count': total_count,
        'natural_count': natural_count,
        'juridico_count': juridico_count,
        'solvent_count': solvent_count,
        'pending_total_count': pending_total_count,
        'client_type': client_type,
        'status_filter': status_filter,
        'solvency_filter': solvency_filter,
        'q': q,
        'client_type_choices': Client.CLIENT_TYPE_CHOICES,
    })


@login_required
@tenant_required
@requires_functionality('view_shipments,create_shipment,view_invoices')
def api_client_detail_json(request, pk):
    client = get_object_or_404(Client.objects.select_related('branch'), pk=pk, tenant=request.tenant)
    doc = (client.document or '').strip()

    shipments = list(
        Shipment.objects.filter(tenant=request.tenant)
        .filter(Q(sender_document__iexact=doc) | Q(recipient_document__iexact=doc))
        .select_related('origin_branch', 'destination_branch')
        .order_by('-create_date')[:10]
    )
    invoices = list(
        Invoice.objects.filter(tenant=request.tenant, client_document__iexact=doc)
        .order_by('-create_date')[:10]
    )
    pending_count = Invoice.objects.filter(tenant=request.tenant, client_document__iexact=doc, state='draft').count()

    doc_parts = doc.split('-', 1)
    doc_prefix = doc_parts[0] if len(doc_parts) == 2 and doc_parts[0] in ('V', 'E', 'J', 'G', 'P') else 'V'
    doc_number = doc_parts[1] if len(doc_parts) == 2 and doc_parts[0] in ('V', 'E', 'J', 'G', 'P') else doc

    curr = getattr(request.tenant, 'currency_symbol', '$') if getattr(request, 'tenant', None) else '$'
    return JsonResponse({
        'success': True,
        'client': {
            'id': client.id,
            'name': client.name,
            'document': client.document,
            'doc_prefix': doc_prefix,
            'doc_number': doc_number,
            'client_type': client.client_type,
            'client_type_label': client.get_client_type_display(),
            'email': client.email or '',
            'phone': client.phone or '',
            'phone_secondary': client.phone_secondary or '',
            'address': client.address or '',
            'notes': client.notes or '',
            'is_active': client.is_active,
            'branch_name': client.branch.name if client.branch else 'General',
            'created_at': timezone.localtime(client.create_date).strftime('%d/%m/%Y') if client.create_date else '—',
            'is_solvent': pending_count == 0,
            'pending_count': pending_count,
            'edit_url': reverse('logistics:client_edit', args=[client.pk]),
            'shipments': [
                {
                    'id': s.id,
                    'tracking_code': s.tracking_code,
                    'route': f"{s.origin_branch.code if s.origin_branch else '—'} → {s.destination_branch.code if s.destination_branch else '—'}",
                    'status_label': s.get_status_display(),
                    'date': timezone.localtime(s.create_date).strftime('%d/%m/%Y') if s.create_date else '—',
                    'amount_bs': f"Bs. {s.quoted_price_bs:,.2f}",
                    'amount_usd': f"{curr} {s.quoted_price:,.2f}",
                }
                for s in shipments
            ],
            'invoices': [
                {
                    'id': inv.id,
                    'invoice_number': inv.invoice_number,
                    'state': inv.state,
                    'state_label': inv.get_state_display(),
                    'date': timezone.localtime(inv.create_date).strftime('%d/%m/%Y') if inv.create_date else '—',
                    'total_bs': f"Bs. {inv.total_bs:,.2f}",
                }
                for inv in invoices
            ],
        },
    })


def _split_doc(doc: str):
    raw = (doc or '').strip().upper()
    parts = raw.split('-', 1)
    if len(parts) == 2 and parts[0] in ('V', 'E', 'J', 'G', 'P'):
        return parts[0], parts[1]
    return 'V', raw


def _parse_and_save_client(request, obj=None):
    client_type = (request.POST.get('client_type') or 'natural').strip()
    if client_type not in ('natural', 'juridico', 'firma'):
        client_type = 'natural'

    doc_prefix = (request.POST.get('doc_prefix') or 'V').strip().upper()
    if doc_prefix not in ('V', 'E', 'J', 'G', 'P'):
        doc_prefix = 'V'
    doc_number = (request.POST.get('doc_number') or '').strip().upper().lstrip('VEJGP-')
    name = (request.POST.get('name') or '').strip()
    phone = normalize_ve_phone(request.POST.get('phone') or '')
    phone_secondary = normalize_ve_phone(request.POST.get('phone_secondary') or '')
    email = (request.POST.get('email') or '').strip()
    address = (request.POST.get('address') or '').strip()
    notes = (request.POST.get('notes') or '').strip()
    is_active = (request.POST.get('is_active') or '').strip() in ('1', 'true', 'True', 'on')

    if not doc_number:
        return None, 'El número de C.I. / RIF es obligatorio.'
    if not name:
        return None, 'El nombre o razón social es obligatorio.'
    if not phone:
        return None, 'El teléfono móvil es obligatorio.'

    full_doc = f"{doc_prefix}-{doc_number}"
    dup_qs = Client.all_objects.filter(tenant=request.tenant, document=full_doc)
    if obj and obj.pk:
        dup_qs = dup_qs.exclude(pk=obj.pk)
    if dup_qs.exists():
        return None, f'Ya existe un cliente registrado con el documento {full_doc}.'

    if obj and obj.pk:
        obj.write_by = request.user
    else:
        obj = Client(
            tenant=request.tenant,
            branch=request.user.branch if request.user.branch_id else None,
            create_by=request.user,
            write_by=request.user,
        )

    obj.client_type = client_type
    obj.document = full_doc
    obj.name = name
    obj.phone = phone
    obj.phone_secondary = phone_secondary
    obj.email = email
    obj.address = address
    obj.notes = notes
    obj.is_active = is_active
    obj.save()
    return obj, None


@login_required
@tenant_required
@requires_functionality('view_shipments,create_shipment,view_invoices')
def client_create_view(request):
    form_data = {
        'client_type': 'natural',
        'doc_prefix': 'V',
        'doc_number': '',
        'name': '',
        'phone': '',
        'phone_secondary': '',
        'email': '',
        'address': '',
        'notes': '',
        'is_active': True,
    }
    if request.method == 'POST':
        obj, err = _parse_and_save_client(request)
        if err:
            messages.error(request, err)
            form_data = {
                'client_type': request.POST.get('client_type', 'natural'),
                'doc_prefix': request.POST.get('doc_prefix', 'V'),
                'doc_number': request.POST.get('doc_number', ''),
                'name': request.POST.get('name', ''),
                'phone': request.POST.get('phone', ''),
                'phone_secondary': request.POST.get('phone_secondary', ''),
                'email': request.POST.get('email', ''),
                'address': request.POST.get('address', ''),
                'notes': request.POST.get('notes', ''),
                'is_active': (request.POST.get('is_active') or '') in ('1', 'true', 'True', 'on'),
            }
        else:
            messages.success(request, f'Cliente {obj.name} ({obj.document}) registrado correctamente.')
            return redirect('logistics:client_list')

    return render(request, 'clients/client_form.html', {
        'is_edit': False,
        'form_data': form_data,
        'doc_prefixes': ('V', 'E', 'J', 'G', 'P'),
    })


@login_required
@tenant_required
@requires_functionality('view_shipments,create_shipment,view_invoices')
def client_edit_view(request, pk):
    client = get_object_or_404(Client, pk=pk, tenant=request.tenant)
    doc_prefix, doc_number = _split_doc(client.document)
    form_data = {
        'client_type': client.client_type,
        'doc_prefix': doc_prefix,
        'doc_number': doc_number,
        'name': client.name,
        'phone': client.phone,
        'phone_secondary': client.phone_secondary,
        'email': client.email,
        'address': client.address,
        'notes': client.notes,
        'is_active': client.is_active,
    }
    if request.method == 'POST':
        obj, err = _parse_and_save_client(request, obj=client)
        if err:
            messages.error(request, err)
            form_data = {
                'client_type': request.POST.get('client_type', client.client_type),
                'doc_prefix': request.POST.get('doc_prefix', doc_prefix),
                'doc_number': request.POST.get('doc_number', doc_number),
                'name': request.POST.get('name', ''),
                'phone': request.POST.get('phone', ''),
                'phone_secondary': request.POST.get('phone_secondary', ''),
                'email': request.POST.get('email', ''),
                'address': request.POST.get('address', ''),
                'notes': request.POST.get('notes', ''),
                'is_active': (request.POST.get('is_active') or '') in ('1', 'true', 'True', 'on'),
            }
        else:
            messages.success(request, f'Cliente {obj.name} ({obj.document}) actualizado correctamente.')
            return redirect('logistics:client_list')

    return render(request, 'clients/client_form.html', {
        'is_edit': True,
        'client': client,
        'form_data': form_data,
        'doc_prefixes': ('V', 'E', 'J', 'G', 'P'),
    })


@login_required
@tenant_required
@requires_functionality('view_shipments,create_shipment,view_invoices')
def api_client_save(request):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Método no permitido.'}, status=405)

    client_id = (request.POST.get('client_id') or '').strip()
    existing = get_object_or_404(Client, pk=int(client_id), tenant=request.tenant) if client_id.isdigit() else None
    obj, err = _parse_and_save_client(request, obj=existing)
    if err:
        return JsonResponse({'success': False, 'error': err}, status=400)

    prefix, number = _split_doc(obj.document)
    tp_type = 'firma_personal' if obj.client_type == 'firma' else obj.client_type
    return JsonResponse({
        'success': True,
        'client_id': obj.pk,
        'message': f'Cliente {obj.name} ({obj.document}) guardado correctamente.',
        'client': {
            'id': obj.pk,
            'name': obj.name,
            'document': obj.document,
            'doc_prefix': prefix,
            'doc_number': number,
            'client_type': tp_type,
            'client_type_label': obj.get_client_type_display(),
            'phone': obj.phone or '',
            'email': obj.email or '',
            'address': obj.address or '',
            'is_solvent': True,
            'pending_count': 0,
        },
    })


@login_required
@tenant_required
@requires_functionality('view_shipments,create_shipment,view_invoices')
@ratelimit(key_prefix='client_search', limit=60, period=60, methods=('GET',))
def api_client_search(request):
    q = (request.GET.get('q') or '').strip()
    if len(q) < 2:
        return JsonResponse({'success': True, 'results': []})

    qs = (
        Client.objects.filter(tenant=request.tenant, is_active=True)
        .filter(Q(document__icontains=q) | Q(name__icontains=q) | Q(phone__icontains=q))
        .order_by('name')[:10]
    )

    _, pending_counts = _build_client_metrics(request.tenant)
    results = []
    for c in qs:
        prefix, number = _split_doc(c.document)
        tp_type = 'firma_personal' if c.client_type == 'firma' else c.client_type
        pending_n = pending_counts.get((c.document or '').strip().upper(), 0)
        results.append({
            'id': c.id,
            'name': c.name,
            'document': c.document,
            'doc_prefix': prefix,
            'doc_number': number,
            'client_type': tp_type,
            'client_type_label': c.get_client_type_display(),
            'phone': c.phone or '',
            'email': c.email or '',
            'address': c.address or '',
            'is_solvent': pending_n == 0,
            'pending_count': pending_n,
        })
    return JsonResponse({'success': True, 'results': results})


@login_required
@tenant_required
@requires_functionality('view_shipments,create_shipment,view_invoices')
@ratelimit(key_prefix='client_check_doc', limit=60, period=60, methods=('GET',))
def api_client_check_document(request):
    """Check exact document uniqueness (prefix + number, e.g. V-20651005 != J-20651005)."""
    raw_doc = (request.GET.get('document') or '').strip().upper()
    exclude_id = (request.GET.get('exclude_id') or '').strip()
    if not raw_doc:
        return JsonResponse({'exists': False})

    prefix, number = _split_doc(raw_doc)
    if not number:
        return JsonResponse({'exists': False})

    normalized = f"{prefix}-{number}"
    compact = f"{prefix}{number}"
    qs = Client.all_objects.filter(
        tenant=request.tenant,
        document__in=[normalized, compact],
    )
    if exclude_id.isdigit():
        qs = qs.exclude(pk=int(exclude_id))

    existing = qs.first()
    if not existing:
        return JsonResponse({'exists': False, 'document': normalized})

    tp_type = 'firma_personal' if existing.client_type == 'firma' else existing.client_type
    return JsonResponse({
        'exists': True,
        'document': normalized,
        'client': {
            'id': existing.id,
            'name': existing.name,
            'document': existing.document,
            'doc_prefix': prefix,
            'doc_number': number,
            'client_type': tp_type,
            'client_type_label': existing.get_client_type_display(),
            'phone': existing.phone or '',
            'email': existing.email or '',
            'address': existing.address or '',
        },
    })
