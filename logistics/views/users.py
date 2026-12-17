import json
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from logistics.decorators import requires_functionality, tenant_required
from logistics.forms import TenantUserForm
from logistics.models import Functionality, FunctionalityGroup, User
from logistics.services.permissions import (
    build_functionalities_history_entry,
    clear_user_functionality_cache,
    get_user_functionality_codenames,
    sync_functionality_catalog,
)


def _scoped_branch(user):
    if user and user.is_authenticated and not user.is_super_admin and user.branch_id:
        return user.branch
    return None


def _scoped_users_for_functionalities(request):
    """Return the queryset of users whose permissions request.user is allowed to manage."""
    qs = User.objects.select_related('tenant', 'branch').annotate(
        permissions_count=Count('functionalities', distinct=True)
    )
    if request.user.is_super_admin:
        if getattr(request, 'tenant', None):
            qs = qs.filter(tenant=request.tenant)
        return qs

    if not getattr(request, 'tenant', None):
        return User.objects.none()

    qs = qs.filter(tenant=request.tenant, is_superuser=False).exclude(role='super_admin')
    user_branch = _scoped_branch(request.user)
    if user_branch:
        qs = qs.filter(branch=user_branch)
    return qs


def _get_paginated_users_for_config(request, category, search, page, page_size):
    base_qs = _scoped_users_for_functionalities(request)
    admin_q = Q(is_superuser=True) | Q(role__in=['super_admin', 'company_admin'])

    if category == 'administrativo':
        user_qs = base_qs.filter(admin_q)
    elif category == 'operativo':
        user_qs = base_qs.filter(~admin_q)
    else:
        user_qs = base_qs

    if search:
        for term in search.split():
            user_qs = user_qs.filter(
                Q(username__icontains=term)
                | Q(first_name__icontains=term)
                | Q(last_name__icontains=term)
                | Q(email__icontains=term)
                | Q(worker_code__icontains=term)
            )

    user_qs = user_qs.order_by('first_name', 'last_name', 'username')
    total_count = user_qs.count()
    total_pages = max(1, (total_count + page_size - 1) // page_size)
    page = max(1, min(page, total_pages))

    offset = (page - 1) * page_size
    results = []
    for u in user_qs[offset : offset + page_size]:
        results.append({
            'id': u.id,
            'username': u.username,
            'full_name': u.display_name,
            'email': u.email or 'Sin correo',
            'first_letter': (u.username[0].upper() if u.username else 'U'),
            'role_display': u.role_display,
            'branch_label': f'{u.branch.city} ({u.branch.code})' if u.branch_id else 'Global / Sin sucursal',
            'tenant_label': u.tenant.name if u.tenant_id else 'Plataforma SaaS',
            'worker_code': u.worker_code or '',
            'permissions_count': u.permissions_count,
            'is_super_admin': u.is_super_admin,
            'is_active': u.is_active,
        })

    return results, total_count, total_pages, page


@login_required
@requires_functionality('manage_functionalities')
def functionality_config_list(request):
    """
    Configuration screen for assigning granular functionality permissions to users,
    modeled after municipal-management's /configuracion-funcionalidades/.
    """
    is_ajax = request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.GET.get('ajax') == '1'
    category = (request.GET.get('category') or request.GET.get('role') or 'todos').strip()
    search = (request.GET.get('search') or request.GET.get('q') or '').strip()

    try:
        page = int(request.GET.get('page', 1))
    except (ValueError, TypeError):
        page = 1
    try:
        page_size = max(1, min(int(request.GET.get('page_size', 8)), 48))
    except (ValueError, TypeError):
        page_size = 8

    if is_ajax:
        results, total_count, total_pages, page = _get_paginated_users_for_config(
            request, category, search, page, page_size
        )
        return JsonResponse({
            'success': True,
            'users': results,
            'total_count': total_count,
            'total_pages': total_pages,
            'page': page,
        })

    if not Functionality.objects.exists():
        sync_functionality_catalog()

    base_qs = _scoped_users_for_functionalities(request)
    admin_q = Q(is_superuser=True) | Q(role__in=['super_admin', 'company_admin'])
    count_admin = base_qs.filter(admin_q).count()
    count_ops = base_qs.filter(~admin_q).count()
    total_users = count_admin + count_ops

    initial_users, total_filtered, total_pages, page = _get_paginated_users_for_config(
        request, category, search, page, page_size
    )

    actor_codes = None if request.user.is_super_admin else set(get_user_functionality_codenames(request.user))
    if actor_codes is not None:
        if request.user.role == 'company_admin':
            actor_codes |= {'view_branch_hierarchies', 'manage_branches'}
        actor_codes.discard('operate_branch')
    groups = FunctionalityGroup.objects.prefetch_related('functionalities').order_by('order', 'name')
    functionalities_json = []
    for group in groups:
        funcs = []
        for f in group.functionalities.all().order_by('name'):
            if actor_codes is not None and f.codename not in actor_codes:
                continue
            funcs.append({
                'id': f.id,
                'codename': f.codename,
                'name': f.name,
                'description': f.description,
            })
        if funcs:
            functionalities_json.append({
                'id': group.id,
                'name': group.name,
                'functionalities': funcs,
            })

    context = {
        'initial_users_json': initial_users,
        'total_users': total_users,
        'count_admin': count_admin,
        'count_ops': count_ops,
        'initial_total_pages': total_pages,
        'initial_total_count': total_filtered,
        'functionalities_json': functionalities_json,
        'search_query': search,
        'active_category': category,
    }
    return render(request, 'users/functionalities_config.html', context)


@login_required
@requires_functionality('manage_functionalities')
def api_user_functionalities(request, pk):
    scoped_qs = _scoped_users_for_functionalities(request)
    target_user = scoped_qs.filter(pk=pk).first()
    if not target_user:
        return JsonResponse(
            {'success': False, 'error': 'No tienes permisos para administrar las funcionalidades de este usuario.'},
            status=403,
        )

    if request.method == 'GET':
        user_funcs = list(target_user.functionalities.values_list('codename', flat=True))
        return JsonResponse({
            'success': True,
            'functionalities': user_funcs,
            'history': target_user.functionalities_history or 'No hay registros previos.',
            'is_super_admin': target_user.is_super_admin,
        })

    if request.method == 'POST':
        try:
            data = json.loads(request.body or '{}')
            codenames = data.get('functionalities', [])
            if not isinstance(codenames, list):
                return JsonResponse({'success': False, 'error': 'Formato inválido de funcionalidades.'}, status=400)

            old_funcs = set(target_user.functionalities.values_list('name', flat=True))
            funcs_qs = Functionality.objects.filter(codename__in=codenames)

            # Prevent privilege escalation: non-super-admins cannot grant permissions they do not possess
            if not request.user.is_super_admin:
                actor_codes = set(get_user_functionality_codenames(request.user))
                if request.user.role == 'company_admin':
                    actor_codes |= {'view_branch_hierarchies', 'manage_branches'}
                actor_codes.discard('operate_branch')
                existing_preserved = target_user.functionalities.exclude(codename__in=actor_codes)
                allowed_selected = funcs_qs.filter(codename__in=actor_codes)
                final_funcs = list(allowed_selected) + list(existing_preserved)
            else:
                final_funcs = list(funcs_qs)

            new_funcs = {f.name for f in final_funcs}
            added = new_funcs - old_funcs
            removed = old_funcs - new_funcs

            if added or removed:
                target_user.functionalities.set(final_funcs)
                clear_user_functionality_cache(target_user)
                entry = build_functionalities_history_entry(added, removed, request.user.username)
                target_user.functionalities_history = entry + (target_user.functionalities_history or '')
                target_user.save(update_fields=['functionalities_history'])

            return JsonResponse({
                'success': True,
                'count': len(final_funcs),
                'history': target_user.functionalities_history or 'No hay registros previos.',
            })
        except json.JSONDecodeError:
            return JsonResponse({'success': False, 'error': 'JSON inválido.'}, status=400)
        except Exception as exc:
            return JsonResponse({'success': False, 'error': str(exc)}, status=400)

    return JsonResponse({'success': False, 'error': 'Método no permitido.'}, status=405)


@login_required
@tenant_required
@requires_functionality('manage_users')
def user_list_view(request):
    user_branch = _scoped_branch(request.user)
    users = User.objects.filter(tenant=request.tenant).select_related('branch').order_by('role', 'username')
    if user_branch:
        users = users.filter(branch=user_branch)
    from .pagination import paginate_queryset
    page_obj, per_page = paginate_queryset(request, users)
    return render(request, 'users/user_list.html', {
        'users': page_obj.object_list,
        'page_obj': page_obj,
        'per_page': per_page,
    })


@login_required
@tenant_required
@requires_functionality('manage_users')
def user_create_view(request):
    user_branch = _scoped_branch(request.user)
    if request.method == 'POST':
        form = TenantUserForm(request.POST, tenant=request.tenant, branch=user_branch)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.tenant = request.tenant
            if user_branch:
                obj.branch = user_branch
            obj.set_password(form.cleaned_data['password'])
            obj.save()
            messages.success(request, f"Empleado '{obj.display_name}' registrado correctamente.")
            return redirect('logistics:user_list')
    else:
        form = TenantUserForm(tenant=request.tenant, branch=user_branch)
    return render(request, 'users/user_form.html', {'form': form, 'is_edit': False})


@login_required
@tenant_required
@requires_functionality('manage_users')
def user_update_view(request, pk):
    user_branch = _scoped_branch(request.user)
    if user_branch:
        employee = User.objects.filter(pk=pk, tenant=request.tenant, branch=user_branch).first()
        if not employee:
            messages.error(request, 'No puedes ver ni editar empleados de otra sucursal.')
            return redirect('logistics:user_list')
    else:
        employee = get_object_or_404(User, pk=pk, tenant=request.tenant)
    if request.method == 'POST':
        form = TenantUserForm(request.POST, instance=employee, tenant=request.tenant, branch=user_branch)
        if form.is_valid():
            obj = form.save(commit=False)
            if user_branch:
                obj.branch = user_branch
            raw_pwd = form.cleaned_data.get('password')
            if raw_pwd:
                obj.set_password(raw_pwd)
            obj.save()
            messages.success(request, f"Empleado '{obj.display_name}' actualizado.")
            return redirect('logistics:user_list')
    else:
        form = TenantUserForm(instance=employee, tenant=request.tenant, branch=user_branch)
    return render(request, 'users/user_form.html', {'form': form, 'employee': employee, 'is_edit': True})
