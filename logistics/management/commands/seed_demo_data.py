from datetime import timedelta
from decimal import Decimal
from django.contrib.gis.geos import Point
from django.core.management.base import BaseCommand
from django.utils import timezone
from logistics.middleware import tenant_context
from logistics.models import (
    Branch,
    DeliveryRoute,
    Functionality,
    FunctionalityGroup,
    Organization,
    RouteStop,
    Shipment,
    ShipmentEvent,
    SubscriptionPlan,
    TariffRule,
    User,
    Vehicle,
)
from logistics.services.pricing import quote_shipment
from logistics.services.routing import optimize_multi_stop_route


class Command(BaseCommand):
    help = 'Carga datos de demostración multi-tenant (2 empresas, sucursales PostGIS, flota, envíos y ruta TSP).'

    def handle(self, *args, **options):
        if Organization.objects.exists():
            self._ensure_national_offices_and_demo_fields()
            self.stdout.write(self.style.SUCCESS('Datos demo y oficinas nacionales actualizados.'))
            return

        self.stdout.write('Inicializando datos semilla de Urban Logistics SaaS...')

        # 1. Subscription Plans
        plan_pro, _ = SubscriptionPlan.objects.get_or_create(
            code='pro',
            defaults={
                'name': 'Plan Profesional',
                'monthly_price': Decimal('149.00'),
                'max_branches': 10,
                'max_vehicles': 30,
                'max_monthly_shipments': 5000,
                'includes_tsp_optimization': True,
            },
        )
        plan_ent, _ = SubscriptionPlan.objects.get_or_create(
            code='enterprise',
            defaults={
                'name': 'Plan Enterprise',
                'monthly_price': Decimal('349.00'),
                'max_branches': 50,
                'max_vehicles': 200,
                'max_monthly_shipments': 50000,
                'includes_tsp_optimization': True,
            },
        )

        # 2. Functionalities
        grp_ops, _ = FunctionalityGroup.objects.get_or_create(name='Operaciones', defaults={'order': 1})
        for codename, name in [
            ('create_shipment', 'Registrar Envíos'),
            ('optimize_routes', 'Optimizar Rutas TSP'),
            ('confirm_delivery', 'Confirmar Entregas'),
        ]:
            Functionality.objects.get_or_create(codename=codename, defaults={'group': grp_ops, 'name': name})

        # 3. Super Admin SaaS
        superadmin, created = User.objects.get_or_create(
            username='joselm2490',
            defaults={
                'first_name': 'José',
                'last_name': 'Super Admin',
                'email': 'joselm2490@gmail.com',
                'role': 'super_admin',
                'is_staff': True,
                'is_superuser': True,
            },
        )
        if created:
            superadmin.set_password('Keiler*2490')
            superadmin.save()

        # 4. Tenant #1: Envíos Express C.A. (EXP)
        org_exp = Organization.objects.create(
            name='Envíos Express C.A.',
            slug='envios-express',
            code_prefix='EXP',
            rif='J-40123456-7',
            email='operaciones@enviosexpress.ve',
            phone='0212-555-0199',
            address='Av. Francisco de Miranda, Torre Express, Chacao, Caracas',
            plan=plan_ent,
            primary_color='#0f3d91',
            secondary_color='#0ea5e9',
            currency_symbol='$',
            active=True,
        )

        # 5. Tenant #2: Rápido Cargo S.A. (RAP)
        org_rap = Organization.objects.create(
            name='Rápido Cargo S.A.',
            slug='rapido-cargo',
            code_prefix='RAP',
            rif='J-50987654-1',
            email='contacto@rapidocargo.ve',
            phone='0212-555-0880',
            address='Av. Principal de Las Mercedes, Caracas',
            plan=plan_pro,
            primary_color='#0f766e',
            secondary_color='#14b8a6',
            currency_symbol='$',
            active=True,
        )

        self._seed_express_tenant(org_exp)
        self._seed_rapido_tenant(org_rap)
        self._ensure_national_offices_and_demo_fields()

        self.stdout.write(self.style.SUCCESS('Datos demo creados exitosamente para ambos tenants.'))

    def _ensure_national_offices_and_demo_fields(self):
        """Ensure multi-state national offices and Zoom-style demo fields exist (idempotent)."""
        org_exp = Organization.objects.filter(code_prefix='EXP').first()
        org_rap = Organization.objects.filter(code_prefix='RAP').first()
        if org_exp:
            with tenant_context(org_exp):
                national_offices = [
                    ('EXP-CCS-01', 'Miranda', 'Chacao', True, True, True),
                    ('EXP-CCS-02', 'Miranda', 'Las Mercedes', True, True, True),
                    ('EXP-CCS-03', 'Distrito Capital', 'Caracas', True, True, True),
                ]
                for code, st, city, cod, pickup, d2d in national_offices:
                    Branch.objects.filter(code=code).update(
                        state=st, city=city, supports_cod=cod, supports_pickup=pickup, supports_door_to_door=d2d
                    )
                extra_offices = [
                    ('EXP-VAL-01', 'Agencia Valencia Centro', 'Carabobo', 'Valencia', 'Av. Bolívar Norte, C.C. Camoruco, Valencia', '0241-824-1100', -68.0077, 10.1805),
                    ('EXP-MCB-01', 'Agencia Maracaibo Bella Vista', 'Zulia', 'Maracaibo', 'Av. Bella Vista con Calle 72, Maracaibo', '0261-792-4500', -71.6125, 10.6666),
                    ('EXP-BQTO-01', 'Agencia Barquisimeto Este', 'Lara', 'Barquisimeto', 'Av. Lara, C.C. Churún Merú, Barquisimeto', '0251-254-3300', -69.2950, 10.0678),
                ]
                for code, name, st, city, addr, phone, lng, lat in extra_offices:
                    Branch.objects.get_or_create(
                        tenant=org_exp,
                        code=code,
                        defaults={
                            'name': name,
                            'state': st,
                            'city': city,
                            'address': addr,
                            'phone': phone,
                            'location': Point(lng, lat, srid=4326),
                            'supports_national': True,
                            'supports_pickup': True,
                            'supports_cod': True,
                            'supports_door_to_door': True,
                        },
                    )
                # Populate Zoom demo dimensions, references and documents on initial shipments
                first_ship = Shipment.objects.filter(tracking_code='EXP-00001').first()
                if first_ship and not first_ship.recipient_document:
                    first_ship.external_reference = 'ORD-2026-8492'
                    first_ship.recipient_document = 'V-18450220'
                    first_ship.length_cm = Decimal('40.00')
                    first_ship.width_cm = Decimal('30.00')
                    first_ship.height_cm = Decimal('20.00')
                    first_ship.volumetric_weight_kg = Decimal('4.80')
                    first_ship.chargeable_weight_kg = Decimal('4.80')
                    first_ship.declared_value = Decimal('350.00')
                    first_ship.insurance_fee = Decimal('7.00')
                    first_ship.save()
        if org_rap:
            with tenant_context(org_rap):
                Branch.objects.filter(code='RAP-01').update(state='Miranda', city='Las Mercedes')
                Branch.objects.get_or_create(
                    tenant=org_rap,
                    code='RAP-MCY-01',
                    defaults={
                        'name': 'Taquilla Maracay Las Delicias',
                        'state': 'Aragua',
                        'city': 'Maracay',
                        'address': 'Av. Las Delicias, C.C. Paseo Las Delicias II',
                        'phone': '0243-242-5500',
                        'location': Point(-67.5911, 10.2640, srid=4326),
                        'supports_national': True,
                        'supports_pickup': True,
                        'supports_cod': True,
                    },
                )

    def _seed_express_tenant(self, org):
        with tenant_context(org):
            b_chacao = Branch.objects.create(
                tenant=org,
                name='Hub Central Chacao',
                code='EXP-CCS-01',
                city='Caracas',
                address='Av. Francisco de Miranda, Chacao, Caracas',
                phone='0212-261-1000',
                location=Point(-66.8535, 10.4910, srid=4326),
                is_hub=True,
            )
            b_mercedes = Branch.objects.create(
                tenant=org,
                name='Agencia Las Mercedes',
                code='EXP-CCS-02',
                city='Caracas',
                address='Calle París con Calle Mucuchíes, Las Mercedes',
                phone='0212-991-2200',
                location=Point(-66.8618, 10.4795, srid=4326),
            )
            b_centro = Branch.objects.create(
                tenant=org,
                name='Agencia El Rosal / Sabana Grande',
                code='EXP-CCS-03',
                city='Caracas',
                address='Av. Casanova, Edif. Centro, Sabana Grande',
                phone='0212-762-3300',
                location=Point(-66.8795, 10.4932, srid=4326),
            )

            # Tariffs
            TariffRule.objects.create(
                tenant=org, name='Urbano Estándar', service_level='standard',
                base_price=Decimal('3.50'), price_per_km=Decimal('0.35'),
                price_per_kg=Decimal('1.10'), min_price=Decimal('4.50'),
                express_multiplier=Decimal('1.00'), is_default=True,
            )
            TariffRule.objects.create(
                tenant=org, name='Express Prioritario', service_level='express',
                base_price=Decimal('5.00'), price_per_km=Decimal('0.45'),
                price_per_kg=Decimal('1.35'), min_price=Decimal('7.00'),
                express_multiplier=Decimal('1.25'),
            )
            TariffRule.objects.create(
                tenant=org, name='Mismo Día (Urgente)', service_level='same_day',
                base_price=Decimal('6.50'), price_per_km=Decimal('0.55'),
                price_per_kg=Decimal('1.50'), min_price=Decimal('9.50'),
                express_multiplier=Decimal('1.45'),
            )

            # Users
            admin_u = User.objects.create_user(
                username='admin_express', password='Demo1234!', email='admin@enviosexpress.ve',
                first_name='Laura', last_name='Mendoza', tenant=org, role='company_admin', branch=b_chacao,
            )
            disp_u = User.objects.create_user(
                username='operador_express', password='Demo1234!', email='despacho@enviosexpress.ve',
                first_name='Diego', last_name='Rojas', tenant=org, role='dispatcher', branch=b_chacao,
            )
            driver_u = User.objects.create_user(
                username='repartidor_express', password='Demo1234!', email='conductor@enviosexpress.ve',
                first_name='Miguel', last_name='Torres', tenant=org, role='driver', branch=b_chacao, phone='0414-882-9910',
            )

            # Vehicles
            v_van = Vehicle.objects.create(
                tenant=org, plate='AB123CD', brand_model='Ford Transit Cargo 2024',
                vehicle_type='van', max_capacity_kg=Decimal('1200.00'),
                home_branch=b_chacao, assigned_driver=driver_u,
                status='on_route', current_location=b_chacao.location,
            )
            Vehicle.objects.create(
                tenant=org, plate='MC890XY', brand_model='Yamaha NMAX Delivery',
                vehicle_type='motorcycle', max_capacity_kg=Decimal('45.00'),
                home_branch=b_mercedes, status='available', current_location=b_mercedes.location,
            )

            # Demo Shipments across Caracas for Multi-Stop Route & Live Tracking Demo
            demo_specs = [
                {
                    'sender': 'TechStore Chacao', 'recip': 'Andrea Velásquez', 'phone': '0412-551-2020',
                    'dest_addr': 'CCCT Nivel C2, Chuao, Caracas', 'd_lat': 10.4848, 'd_lng': -66.8544,
                    'desc': 'Laptop Corporativa 14" (Caja sellada)', 'weight': Decimal('2.80'),
                    'service': 'express', 'status': 'in_transit',
                },
                {
                    'sender': 'Farmacia Los Palos Grandes', 'recip': 'Dr. Roberto Silva', 'phone': '0414-311-4455',
                    'dest_addr': 'Clínica El Ávila, Altamira, Caracas', 'd_lat': 10.5015, 'd_lng': -66.8482,
                    'desc': 'Insumos Médicos Refrigerados', 'weight': Decimal('4.20'),
                    'service': 'same_day', 'status': 'out_for_delivery',
                },
                {
                    'sender': 'Editorial Caracas', 'recip': 'Librería Central Plaza Venezuela', 'phone': '0424-900-1122',
                    'dest_addr': 'Torre Polar, Plaza Venezuela, Caracas', 'd_lat': 10.4968, 'd_lng': -66.8858,
                    'desc': 'Lote de 12 libros técnicos', 'weight': Decimal('6.50'),
                    'service': 'standard', 'status': 'out_for_delivery',
                },
                {
                    'sender': 'Repuestos del Este', 'recip': 'Taller AutoMaster El Hatillo', 'phone': '0416-771-8899',
                    'dest_addr': 'La Trinidad, Zona Industrial, Caracas', 'd_lat': 10.4310, 'd_lng': -66.8675,
                    'desc': 'Kit de frenos cerámicos', 'weight': Decimal('8.10'),
                    'service': 'standard', 'status': 'assigned',
                },
                {
                    'sender': 'Boutique Las Mercedes', 'recip': 'Sofía Herrera', 'phone': '0414-202-3030',
                    'dest_addr': 'Bello Monte, Av. Leonardo Da Vinci', 'd_lat': 10.4882, 'd_lng': -66.8740,
                    'desc': 'Paquete textil premium', 'weight': Decimal('1.40'),
                    'service': 'express', 'status': 'created',
                },
            ]

            created_shipments = []
            for spec in demo_specs:
                q = quote_shipment(
                    tenant=org,
                    origin_lat=b_chacao.latitude,
                    origin_lng=b_chacao.longitude,
                    dest_lat=spec['d_lat'],
                    dest_lng=spec['d_lng'],
                    weight_kg=spec['weight'],
                    service_level=spec['service'],
                )
                coords = q['coords_latlng']
                # Position in-transit shipment ~30% along its route
                if spec['status'] in ('in_transit', 'out_for_delivery') and len(coords) > 4:
                    mid_idx = len(coords) // 3
                    cur_lat, cur_lng = coords[mid_idx]
                    rem_km = (q['distance_km'] * Decimal('0.68')).quantize(Decimal('0.01'))
                    rem_eta = max(3, int(round(q['duration_min'] * 0.68)))
                else:
                    cur_lat, cur_lng = b_chacao.latitude, b_chacao.longitude
                    rem_km = q['distance_km']
                    rem_eta = q['duration_min']

                ship = Shipment.objects.create(
                    tenant=org,
                    status=spec['status'],
                    service_level=spec['service'],
                    sender_name=spec['sender'],
                    sender_phone='0212-555-1200',
                    recipient_name=spec['recip'],
                    recipient_phone=spec['phone'],
                    origin_branch=b_chacao,
                    origin_address=b_chacao.address,
                    origin_location=b_chacao.location,
                    destination_address=spec['dest_addr'],
                    destination_location=Point(spec['d_lng'], spec['d_lat'], srid=4326),
                    current_location=Point(cur_lng, cur_lat, srid=4326),
                    description=spec['desc'],
                    weight_kg=spec['weight'],
                    tariff_rule=q['tariff_rule'],
                    quoted_price=q['total_price'],
                    distance_km=q['distance_km'],
                    estimated_duration_min=q['duration_min'],
                    remaining_distance_km=rem_km,
                    remaining_eta_min=rem_eta,
                    eta_timestamp=timezone.now() + timedelta(minutes=rem_eta),
                    route_geometry=q['linestring'],
                    assigned_driver=driver_u if spec['status'] != 'created' else None,
                    assigned_vehicle=v_van if spec['status'] != 'created' else None,
                    create_by=disp_u,
                )
                ShipmentEvent.objects.create(
                    tenant=org,
                    shipment=ship,
                    status='created',
                    title='Paquete recibido en Hub Central Chacao',
                    description=f"Guía generada con QR • Costo {org.currency_symbol}{q['total_price']}.",
                    location=b_chacao.location,
                    location_label=b_chacao.name,
                    create_by=disp_u,
                )
                if spec['status'] in ('in_transit', 'out_for_delivery'):
                    ShipmentEvent.objects.create(
                        tenant=org,
                        shipment=ship,
                        status=spec['status'],
                        title='En recorrido hacia destino (GPS Activo)',
                        description=f"Unidad {v_van.plate} conducida por {driver_u.display_name}.",
                        location=ship.current_location,
                        location_label='En ruta urbana Caracas',
                        create_by=driver_u,
                    )
                created_shipments.append(ship)

            # Create an optimized multi-stop TSP route for the driver
            route = DeliveryRoute.objects.create(
                tenant=org,
                name='Ruta Caracas Este & Centro (Demo TSP)',
                route_date=timezone.localdate(),
                origin_branch=b_chacao,
                driver=driver_u,
                vehicle=v_van,
                status='in_progress',
                create_by=admin_u,
            )
            route_stops = []
            for idx, ship in enumerate(created_shipments[:4], start=1):
                st = RouteStop.objects.create(
                    tenant=org, route=route, shipment=ship, sequence_order=idx,
                )
                route_stops.append(st)

            tsp_res = optimize_multi_stop_route(
                b_chacao.latitude,
                b_chacao.longitude,
                [{'id': st.id, 'lat': st.shipment.destination_lat, 'lng': st.shipment.destination_lng} for st in route_stops],
            )
            stop_map = {st.id: st for st in route_stops}
            leg_map = {leg['stop_id']: leg for leg in tsp_res['legs']}
            for new_order, sid in enumerate(tsp_res['ordered_stop_ids'], start=1):
                st = stop_map[sid]
                st.sequence_order = new_order
                st.leg_distance_km = leg_map.get(sid, {}).get('distance_km', Decimal('0.00'))
                st.leg_duration_min = leg_map.get(sid, {}).get('duration_min', 0)
                st.save(update_fields=['sequence_order', 'leg_distance_km', 'leg_duration_min'])

            route.is_optimized = True
            route.total_distance_km = tsp_res['total_distance_km']
            route.estimated_duration_min = tsp_res['estimated_duration_min']
            route.distance_saved_km = tsp_res['distance_saved_km']
            route.route_geometry = tsp_res['linestring']
            route.save()

    def _seed_rapido_tenant(self, org):
        with tenant_context(org):
            b_val = Branch.objects.create(
                tenant=org,
                name='Centro Logístico Las Mercedes',
                code='RAP-01',
                city='Caracas',
                address='Av. Principal de Las Mercedes, Caracas',
                phone='0212-993-4040',
                location=Point(-66.8595, 10.4810, srid=4326),
                is_hub=True,
            )
            TariffRule.objects.create(
                tenant=org, name='Tarifa Rápido Estándar', service_level='standard',
                base_price=Decimal('4.00'), price_per_km=Decimal('0.40'),
                price_per_kg=Decimal('1.00'), min_price=Decimal('5.00'),
                express_multiplier=Decimal('1.00'), is_default=True,
            )
            admin_r = User.objects.create_user(
                username='admin_rapido', password='Demo1234!', email='admin@rapidocargo.ve',
                first_name='Andrés', last_name='Paredes', tenant=org, role='company_admin', branch=b_val,
            )
            driver_r = User.objects.create_user(
                username='driver_rapido', password='Demo1234!', email='chofer@rapidocargo.ve',
                first_name='Luis', last_name='Gómez', tenant=org, role='driver', branch=b_val,
            )
            v_r = Vehicle.objects.create(
                tenant=org, plate='RC777ZZ', brand_model='Toyota Hiace Carga',
                vehicle_type='van', max_capacity_kg=Decimal('900.00'),
                home_branch=b_val, assigned_driver=driver_r, current_location=b_val.location,
            )
            q = quote_shipment(
                tenant=org,
                origin_lat=b_val.latitude, origin_lng=b_val.longitude,
                dest_lat=10.5060, dest_lng=-66.9146,
                weight_kg=Decimal('3.00'), service_level='standard',
            )
            ship = Shipment.objects.create(
                tenant=org,
                status='in_transit',
                service_level='standard',
                sender_name='Importadora Delta',
                sender_phone='0212-993-0001',
                recipient_name='Inversiones Capitolio',
                recipient_phone='0414-123-4567',
                origin_branch=b_val,
                origin_address=b_val.address,
                origin_location=b_val.location,
                destination_address='Av. Universidad, Centro de Caracas',
                destination_location=Point(-66.9146, 10.5060, srid=4326),
                current_location=b_val.location,
                description='Documentos legales y muestras comerciales',
                weight_kg=Decimal('3.00'),
                tariff_rule=q['tariff_rule'],
                quoted_price=q['total_price'],
                distance_km=q['distance_km'],
                estimated_duration_min=q['duration_min'],
                remaining_distance_km=q['distance_km'],
                remaining_eta_min=q['duration_min'],
                route_geometry=q['linestring'],
                assigned_driver=driver_r,
                assigned_vehicle=v_r,
                create_by=admin_r,
            )
            ShipmentEvent.objects.create(
                tenant=org,
                shipment=ship,
                status='in_transit',
                title='Encomienda en tránsito (Tenant #2 aislado)',
                description='Este envío pertenece exclusivamente a Rápido Cargo S.A.',
                location=b_val.location,
                location_label=b_val.name,
                create_by=admin_r,
            )
