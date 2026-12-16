from django.utils import timezone


# Canonical catalog of granular permissions (Functionalities) grouped by module.
# Each tuple: (group_name, group_order, [(codename, name, description), ...])
FUNCTIONALITY_CATALOG = [
    (
        'Operaciones y Envíos',
        1,
        [
            (
                'view_shipments',
                'Ver Guías y Envíos',
                'Permite listar y consultar el detalle, piezas e historial de guías y envíos.',
            ),
            (
                'create_shipment',
                'Registrar Envíos',
                'Permite cotizar y registrar nuevas guías de envío.',
            ),
            (
                'edit_shipments',
                'Editar y Actualizar Envíos',
                'Permite editar datos y actualizar el estado de guías de envío.',
            ),
            (
                'print_shipment_labels',
                'Imprimir Etiquetas PDF/QR',
                'Permite generar y descargar etiquetas PDF/QR de envíos.',
            ),
            (
                'sync_exchange_rate',
                'Sincronizar Tasa BCV',
                'Permite sincronizar manualmente la tasa cambiaria oficial USD/Bs.',
            ),
        ],
    ),
    (
        'Facturación Fiscal',
        2,
        [
            (
                'view_invoices',
                'Ver Facturas Fiscales',
                'Permite listar, consultar detalle y descargar PDF de facturas fiscales.',
            ),
            (
                'edit_invoices',
                'Editar y Reemitir Facturas',
                'Permite editar borradores y reemitir facturas fiscales.',
            ),
            (
                'process_invoice_payments',
                'Procesar Pagos de Facturas',
                'Permite registrar pagos, validar referencias y marcar facturas como pagadas.',
            ),
            (
                'cancel_invoices',
                'Anular Facturas',
                'Permite anular facturas fiscales dejando motivo de auditoría.',
            ),
        ],
    ),
    (
        'Sucursales y Operaciones de Agencia',
        3,
        [
            (
                'operate_branch',
                'Operar Panel de Sucursal',
                'Permite acceder al portal de sucursal para recibir, despachar y entregar envíos.',
            ),
            (
                'view_branch_hierarchies',
                'Ver Jerarquías de Sucursales',
                'Permite visualizar la estructura jerárquica de sucursales principales, primarias y secundarias.',
            ),
            (
                'manage_branches',
                'Gestionar Sucursales y Agencias',
                'Permite listar, crear y editar sucursales y agencias.',
            ),
            (
                'manage_affiliates',
                'Gestionar Afiliados y Franquicias',
                'Permite administrar sucursales afiliadas y franquicias de la red.',
            ),
        ],
    ),
    (
        'Depósito y Custodia',
        4,
        [
            (
                'operate_warehouse',
                'Operar Depósito y Custodia',
                'Permite inspeccionar mercancía, despachar tramos y crear o recibir manifiestos en depósito.',
            ),
        ],
    ),
    (
        'Rutas y Reparto',
        5,
        [
            (
                'view_routes',
                'Ver Rutas de Reparto',
                'Permite consultar la lista y el detalle de rutas de reparto.',
            ),
            (
                'optimize_routes',
                'Crear y Optimizar Rutas TSP',
                'Permite crear rutas multi-parada, optimizar recorridos TSP e iniciar rutas.',
            ),
            (
                'access_driver_app',
                'Acceder a App Repartidor',
                'Permite acceder al panel de repartidor, confirmar manifiestos y reportar llegadas.',
            ),
            (
                'confirm_delivery',
                'Confirmar Entregas',
                'Permite confirmar entregas finales (POD) y reportar posición GPS.',
            ),
        ],
    ),
    (
        'Flota, Tarifas y Personal',
        6,
        [
            (
                'manage_vehicles',
                'Gestionar Flota de Vehículos',
                'Permite listar, registrar y editar vehículos de la empresa o sucursal.',
            ),
            (
                'manage_tariffs',
                'Gestionar Tarifas Peso/Km',
                'Permite crear y editar reglas tarifarias por peso y distancia.',
            ),
            (
                'manage_users',
                'Gestionar Equipo y Usuarios',
                'Permite listar, registrar y editar usuarios de la empresa o sucursal.',
            ),
        ],
    ),
    (
        'Seguridad y Configuración',
        7,
        [
            (
                'manage_functionalities',
                'Configurar Funcionalidades y Permisos',
                'Permite acceder a la configuración de funcionalidades para asignar o revocar permisos a usuarios.',
            ),
            (
                'view_change_history',
                'Ver Historial de Cambios',
                'Permite visualizar el historial de cambios de permisos asignados a usuarios.',
            ),
        ],
    ),
]

ALL_FUNCTIONALITY_CODENAMES = [
    codename
    for _, _, items in FUNCTIONALITY_CATALOG
    for codename, _, _ in items
]

# Initial permission presets assigned when a user is created (or migrated from legacy roles).
# After creation, authorization is strictly governed by user.functionalities, never by user.role.
ROLE_DEFAULT_FUNCTIONALITIES = {
    'super_admin': list(ALL_FUNCTIONALITY_CODENAMES),
    'company_admin': [
        'view_shipments',
        'create_shipment',
        'edit_shipments',
        'print_shipment_labels',
        'sync_exchange_rate',
        'view_invoices',
        'edit_invoices',
        'process_invoice_payments',
        'cancel_invoices',
        'operate_branch',
        'operate_warehouse',
        'view_routes',
        'optimize_routes',
        'access_driver_app',
        'confirm_delivery',
        'manage_vehicles',
        'manage_users',
        'manage_functionalities',
        'view_change_history',
    ],
    'dispatcher': [
        'view_shipments',
        'create_shipment',
        'edit_shipments',
        'print_shipment_labels',
        'sync_exchange_rate',
        'view_invoices',
        'edit_invoices',
        'process_invoice_payments',
        'cancel_invoices',
        'operate_branch',
    ],
    'warehouse': [
        'view_shipments',
        'print_shipment_labels',
        'operate_warehouse',
        'view_routes',
        'optimize_routes',
    ],
    'driver': [
        'access_driver_app',
        'confirm_delivery',
    ],
}


def sync_functionality_catalog(apps_registry=None):
    """Idempotently create/update all FunctionalityGroup and Functionality records."""
    if apps_registry is not None:
        FunctionalityGroup = apps_registry.get_model('logistics', 'FunctionalityGroup')
        Functionality = apps_registry.get_model('logistics', 'Functionality')
    else:
        from logistics.models import FunctionalityGroup, Functionality

    code_to_obj = {}
    for group_name, order, items in FUNCTIONALITY_CATALOG:
        group, _ = FunctionalityGroup.objects.update_or_create(
            name=group_name,
            defaults={'order': order},
        )
        for codename, name, description in items:
            func, _ = Functionality.objects.update_or_create(
                codename=codename,
                defaults={
                    'group': group,
                    'name': name,
                    'description': description,
                },
            )
            code_to_obj[codename] = func

    # Remove legacy empty groups if all their functionalities were reassigned
    for legacy_name in ('Operaciones',):
        FunctionalityGroup.objects.filter(name=legacy_name, functionalities__isnull=True).delete()

    return code_to_obj


def assign_default_functionalities(user, overwrite=False, apps_registry=None):
    """Assign default permissions matching the user's initial role profile."""
    if not user or not getattr(user, 'pk', None):
        return
    if not overwrite and user.functionalities.exists():
        return

    if apps_registry is not None:
        Functionality = apps_registry.get_model('logistics', 'Functionality')
    else:
        from logistics.models import Functionality

    role_key = 'super_admin' if getattr(user, 'is_superuser', False) else (getattr(user, 'role', '') or 'dispatcher')
    codenames = ROLE_DEFAULT_FUNCTIONALITIES.get(role_key, [])
    if not codenames:
        return

    funcs = list(Functionality.objects.filter(codename__in=codenames))
    if funcs:
        user.functionalities.set(funcs)
        clear_user_functionality_cache(user)


def clear_user_functionality_cache(user):
    if hasattr(user, '_cached_functionality_codenames'):
        delattr(user, '_cached_functionality_codenames')


def get_user_functionality_codenames(user):
    if not user or not getattr(user, 'is_authenticated', False):
        return frozenset()
    cached = getattr(user, '_cached_functionality_codenames', None)
    if cached is None:
        cached = frozenset(user.functionalities.values_list('codename', flat=True))
        user._cached_functionality_codenames = cached
    return cached


def user_has_functionality(user, codename, allow_superuser=True):
    """
    Pure permission check based on user.functionalities (no role bypass).
    Super Admin (SaaS global owner) bypasses only when allow_superuser=True.
    Supports a single codename, comma-separated string, or iterable (OR semantics).
    """
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if allow_superuser and getattr(user, 'is_super_admin', False):
        return True

    if isinstance(codename, str):
        if ',' in codename:
            targets = [c.strip() for c in codename.split(',') if c.strip()]
        else:
            targets = [codename.strip()]
    else:
        targets = [str(c).strip() for c in codename if c]

    if not targets:
        return False

    user_codes = get_user_functionality_codenames(user)
    return any(code in user_codes for code in targets)


def build_functionalities_history_entry(added_names, removed_names, actor_username=None):
    """Build a timestamped audit entry matching municipal-management's history format."""
    timestamp = timezone.localtime().strftime('%d/%m/%Y %H:%M')
    actor = actor_username or 'Sistema'
    entry = f'[{timestamp}] Modificado por {actor}:\n'
    if added_names:
        entry += f" • Se agregaron: {', '.join(sorted(added_names))}\n"
    if removed_names:
        entry += f" • Se quitaron: {', '.join(sorted(removed_names))}\n"
    entry += '\n'
    return entry
