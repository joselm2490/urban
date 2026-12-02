import json
from decimal import Decimal
from unittest.mock import patch
from django.contrib.gis.geos import Point
from django.core.exceptions import PermissionDenied
from django.test import TestCase, Client
from django.urls import reverse
from logistics.middleware import tenant_context
from logistics.models import (
    Branch,
    DeliveryRoute,
    Invoice,
    InvoiceAuditLog,
    Organization,
    RouteStop,
    Sequence,
    Shipment,
    SubscriptionPlan,
    TariffRule,
    User,
    Vehicle,
)
from logistics.services.pdf_label import generate_shipping_label_pdf
from logistics.services.pricing import (
    calculate_office_weight_freight,
    calculate_package_weights,
    determine_shipping_zone,
    find_nearest_branch,
    quote_shipment,
    search_offices,
)
from logistics.services.routing import optimize_multi_stop_route


class UrbanLogisticsSaaSTests(TestCase):
    def setUp(self):
        self.plan = SubscriptionPlan.objects.create(
            name='Pro Test', code='pro_test', monthly_price=Decimal('99.00')
        )
        self.org_a = Organization.objects.create(
            name='Express Alpha', slug='express-alpha', code_prefix='ALP',
            email='alpha@test.com', plan=self.plan,
        )
        self.org_b = Organization.objects.create(
            name='Cargo Beta', slug='cargo-beta', code_prefix='BET',
            email='beta@test.com', plan=self.plan,
        )

        self.admin_a = User.objects.create_user(
            username='admin_a', password='Password123!', tenant=self.org_a, role='company_admin'
        )
        self.driver_a = User.objects.create_user(
            username='driver_a', password='Password123!', tenant=self.org_a, role='driver'
        )
        self.admin_b = User.objects.create_user(
            username='admin_b', password='Password123!', tenant=self.org_b, role='company_admin'
        )

        with tenant_context(self.org_a):
            self.branch_a1 = Branch.objects.create(
                tenant=self.org_a, name='Chacao Hub', code='A1', city='Caracas',
                address='Chacao', location=Point(-66.8535, 10.4910, srid=4326), is_hub=True
            )
            self.branch_a2 = Branch.objects.create(
                tenant=self.org_a, name='Catia Agency', code='A2', city='Caracas',
                address='Catia', location=Point(-66.9420, 10.5150, srid=4326)
            )
            self.tariff_a = TariffRule.objects.create(
                tenant=self.org_a, name='Std Alpha', service_level='standard',
                base_price=Decimal('4.00'), price_per_km=Decimal('0.50'),
                price_per_kg=Decimal('1.00'), min_price=Decimal('5.00'), is_default=True
            )
            self.vehicle_a = Vehicle.objects.create(
                tenant=self.org_a, plate='AA111BB', brand_model='Van Test',
                home_branch=self.branch_a1, assigned_driver=self.driver_a
            )

        with tenant_context(self.org_b):
            self.branch_b1 = Branch.objects.create(
                tenant=self.org_b, name='Beta Hub', code='B1', city='Valencia',
                address='Valencia', location=Point(-68.0077, 10.1620, srid=4326), is_hub=True
            )

    def test_multi_tenant_isolation_manager(self):
        """TenantManager strictly isolates Branch queries between Organization A and B."""
        with tenant_context(self.org_a):
            codes_a = list(Branch.objects.values_list('code', flat=True))
            self.assertEqual(set(codes_a), {'A1', 'A2'})

        with tenant_context(self.org_b):
            codes_b = list(Branch.objects.values_list('code', flat=True))
            self.assertEqual(codes_b, ['B1'])

        self.assertEqual(Branch.all_objects.count(), 3)

    def test_atomic_per_tenant_sequence(self):
        """Sequence allocates unique sequential codes isolated per tenant."""
        c1 = Sequence.allocate_next(self.org_a, 'shipment', default_prefix='ALP', padding=5)
        c2 = Sequence.allocate_next(self.org_a, 'shipment', default_prefix='ALP', padding=5)
        b1 = Sequence.allocate_next(self.org_b, 'shipment', default_prefix='BET', padding=5)
        self.assertEqual(c1, 'ALP-00001')
        self.assertEqual(c2, 'ALP-00002')
        self.assertEqual(b1, 'BET-00001')

    def test_postgis_nearest_branch(self):
        """PostGIS Distance query finds the exact nearest active branch for a coordinate."""
        near_chacao = find_nearest_branch(self.org_a, 10.4920, -66.8550)
        self.assertIsNotNone(near_chacao)
        self.assertEqual(near_chacao['code'], 'A1')

        near_catia = find_nearest_branch(self.org_a, 10.5140, -66.9400)
        self.assertIsNotNone(near_catia)
        self.assertEqual(near_catia['code'], 'A2')

    @patch('logistics.services.routing.requests.get', side_effect=Exception('offline test'))
    def test_dynamic_quote_and_tsp_fallback(self, _mock_get):
        """Quote calculator and multi-stop TSP work accurately with 2-decimal precision even offline."""
        quote = quote_shipment(
            tenant=self.org_a,
            origin_lat=10.4910, origin_lng=-66.8535,
            dest_lat=10.4795, dest_lng=-66.8618,
            weight_kg=Decimal('3.25'),
            service_level='standard',
        )
        self.assertEqual(quote['provider'], 'fallback')
        self.assertGreater(quote['distance_km'], Decimal('0.00'))
        self.assertEqual(quote['total_price'].as_tuple().exponent, -2)

        tsp = optimize_multi_stop_route(10.4910, -66.8535, [
            {'id': 1, 'lat': 10.5150, 'lng': -66.9420},  # Far (Catia)
            {'id': 2, 'lat': 10.4890, 'lng': -66.8550},  # Very close (Chacao)
            {'id': 3, 'lat': 10.4960, 'lng': -66.8850},  # Mid (Plaza Venezuela)
        ])
        # Optimal order from Chacao must visit stop 2 first, then 3, then 1
        self.assertEqual(tsp['ordered_stop_ids'], [2, 3, 1])
        self.assertIsNotNone(tsp['linestring'])

    @patch('logistics.services.routing.requests.get', side_effect=Exception('offline test'))
    def test_pdf_qr_label_and_public_simulator_and_driver_pod(self, _mock_get):
        """End-to-end test: PDF+QR generation, public live simulator, and driver digital signature delivery."""
        with tenant_context(self.org_a):
            q = quote_shipment(self.org_a, 10.4910, -66.8535, 10.4800, -66.8650, Decimal('2.00'))
            ship = Shipment.objects.create(
                tenant=self.org_a,
                sender_name='Tienda A', sender_phone='0414-000',
                recipient_name='Cliente B', recipient_phone='0424-111',
                origin_branch=self.branch_a1, origin_address='Chacao',
                origin_location=self.branch_a1.location,
                destination_address='Las Mercedes',
                destination_location=Point(-66.8650, 10.4800, srid=4326),
                description='Paquete Test', weight_kg=Decimal('2.00'),
                quoted_price=q['total_price'], distance_km=q['distance_km'],
                estimated_duration_min=q['duration_min'],
                remaining_distance_km=q['distance_km'], remaining_eta_min=q['duration_min'],
                route_geometry=q['linestring'], assigned_driver=self.driver_a,
            )

        # 1. PDF label generation
        pdf_bytes = generate_shipping_label_pdf(ship, f"http://localhost:8001/track/{ship.tracking_code}/")
        self.assertTrue(pdf_bytes.startswith(b'%PDF'))
        self.assertGreater(len(pdf_bytes), 1000)

        # 2. Public Tracking & Live Simulator (no login required)
        client = Client()
        resp = client.get(reverse('logistics:public_tracking_detail', args=[ship.tracking_code]))
        self.assertEqual(resp.status_code, 200)

        sim_resp = client.post(
            reverse('logistics:api_tracking_simulate_step', args=[ship.tracking_code]),
            data=json.dumps({'action': 'step', 'progress': 0.5}),
            content_type='application/json',
        )
        self.assertEqual(sim_resp.status_code, 200)
        sim_json = sim_resp.json()
        self.assertTrue(sim_json['success'])
        self.assertEqual(sim_json['data']['status'], 'in_transit')

        # 3. Driver Proof of Delivery confirmation (with Base64 digital signature)
        self.assertTrue(client.login(username='driver_a', password='Password123!'))
        pod_resp = client.post(
            reverse('logistics:api_driver_confirm_delivery', args=[ship.pk]),
            data={
                'received_by_name': 'Cliente B',
                'delivery_notes': 'Entregado en puerta',
                'signature_data': 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=',
            },
        )
        self.assertEqual(pod_resp.status_code, 200)
        ship.refresh_from_db()
        self.assertEqual(ship.status, 'delivered')
        self.assertEqual(ship.remaining_eta_min, 0)
        self.assertTrue(bool(ship.signature_data))

    def test_zoom_volumetric_weight_and_cubic_feet_formula(self):
        """Verify exact ZOOM formula: (L*W*H)/5000, max(real, vol), and maritime ft3 ceil(x*2)/2."""
        # 40x30x20 / 5000 = 4.80 kg > 2.00 kg real -> volumetric wins
        res = calculate_package_weights(
            real_weight_kg=Decimal('2.00'),
            length_cm=Decimal('40'),
            width_cm=Decimal('30'),
            height_cm=Decimal('20'),
            pieces_count=1,
        )
        self.assertEqual(res['volumetric_weight_kg'], Decimal('4.80'))
        self.assertEqual(res['chargeable_weight_kg'], Decimal('4.80'))
        self.assertEqual(res['billing_basis'], 'volumetric')
        # 40*0.3937 * 30*0.3937 * 20*0.3937 / 1728 ~= 0.8475 ft3 -> ceil(0.8475*2)/2 = 1.00 ft3
        self.assertEqual(res['billable_cubic_feet'], Decimal('1.00'))

        # Heavy compact box: 10 kg real vs 0.20 kg volumetric -> real wins
        res_real = calculate_package_weights(Decimal('10.00'), Decimal('10'), Decimal('10'), Decimal('10'))
        self.assertEqual(res_real['chargeable_weight_kg'], Decimal('10.00'))
        self.assertEqual(res_real['billing_basis'], 'real')

    @patch('logistics.services.routing.requests.get', side_effect=Exception('offline test'))
    def test_zoom_public_calculator_offices_and_document_tracking(self, _mock_get):
        """Verify weight-only TEALCA zonal pricing, SPE insurance, COD, PostGIS office locator, and tracking by Cédula/Reference."""
        # Weight-only: even if box dimensions are passed, billing uses strictly real weight_kg (1.00 kg)
        q_cod = quote_shipment(
            tenant=self.org_a,
            origin_lat=10.4910, origin_lng=-66.8535,
            dest_lat=10.4795, dest_lng=-66.8618,
            weight_kg=Decimal('1.00'),
            length_cm=Decimal('50'), width_cm=Decimal('40'), height_cm=Decimal('30'),
            package_type='merchandise', declared_value=Decimal('100.00'),
            payment_modality='cod', delivery_modality='pickup_office',
        )
        # Urban Gran Caracas (Zona 1), 1.00 kg: CONTADO=$3.36, COD=$3.54 -> cod_fee=$0.18
        self.assertEqual(q_cod['zone'], 1)
        self.assertEqual(q_cod['chargeable_weight_kg'], Decimal('1.00'))
        self.assertEqual(q_cod['billing_basis'], 'real')
        self.assertEqual(q_cod['freight_subtotal'], Decimal('3.36'))
        self.assertEqual(q_cod['freight_total'], Decimal('3.54'))
        self.assertEqual(q_cod['cod_fee'], Decimal('0.18'))
        self.assertEqual(q_cod['insurance_fee'], Decimal('2.00'))  # 2% of 100
        self.assertEqual(q_cod['door_to_door_fee'], Decimal('0.00'))
        # Subtotal = Flete COD + Protección; IVA = 16% of Subtotal; FPO = 8% of CONTADO base freight (<30 kg)
        expected_subtotal = q_cod['freight_total'] + q_cod['insurance_fee']
        self.assertEqual(q_cod['subtotal'], expected_subtotal)
        self.assertEqual(q_cod['iva_fee'], (expected_subtotal * Decimal('0.16')).quantize(Decimal('0.01')))
        self.assertEqual(q_cod['postal_stamp_fee'], (q_cod['freight_subtotal'] * Decimal('0.08')).quantize(Decimal('0.01')))
        self.assertEqual(q_cod['total_price'], q_cod['subtotal'] + q_cod['iva_fee'] + q_cod['postal_stamp_fee'])
        self.assertEqual(q_cod['total_price_bs'], q_cod['subtotal_bs'] + q_cod['iva_fee_bs'] + q_cod['postal_stamp_fee_bs'])

        # Verify TEALCA Zonas 1..5 brackets, >4 kg extra-kg calculation, Nueva Esparta Zona 5, and FPO=0 for >=30 kg
        self.assertEqual(determine_shipping_zone(Decimal('15.00'))[0], 1)
        self.assertEqual(determine_shipping_zone(Decimal('180.00'))[0], 2)
        self.assertEqual(determine_shipping_zone(Decimal('450.00'))[0], 3)
        self.assertEqual(determine_shipping_zone(Decimal('750.00'))[0], 4)
        self.assertEqual(determine_shipping_zone(Decimal('250.00'), dest_lat=10.9577, dest_lng=-63.8697)[0], 5)

        # Zona 2 CONTADO 2 kg = $6.56; COD 2 kg = $6.90
        z2_2kg = calculate_office_weight_freight(Decimal('2.00'), zone=2, payment_modality='prepaid')
        self.assertEqual(z2_2kg['freight_total_usd'], Decimal('6.56'))
        z2_2kg_cod = calculate_office_weight_freight(Decimal('2.00'), zone=2, payment_modality='cod')
        self.assertEqual(z2_2kg_cod['freight_total_usd'], Decimal('6.90'))

        # Zona 3 CONTADO 6 kg: 4kg base ($13.22) + 2 extra kg * $2.49 = $18.20
        z3_6kg = calculate_office_weight_freight(Decimal('6.00'), zone=3, payment_modality='prepaid')
        self.assertEqual(z3_6kg['freight_total_usd'], Decimal('18.20'))

        # Zona 5 Nueva Esparta 35 kg: FPO must be $0.00 (>= 30 kg)
        q_heavy = quote_shipment(
            tenant=self.org_a,
            origin_lat=10.4910, origin_lng=-66.8535,
            dest_lat=10.9577, dest_lng=-63.8697,
            weight_kg=Decimal('35.00'),
            package_type='merchandise', declared_value=Decimal('50.00'),
            payment_modality='prepaid', delivery_modality='pickup_office',
        )
        self.assertEqual(q_heavy['zone'], 5)
        self.assertFalse(q_heavy['fpo_applicable'])
        self.assertEqual(q_heavy['postal_stamp_fee'], Decimal('0.00'))
        self.assertEqual(q_heavy['postal_stamp_fee_bs'], Decimal('0.00'))
        # 30kg base ($86.08) + 5 extra kg * $2.55 = $98.83
        self.assertEqual(q_heavy['freight_subtotal'], Decimal('98.83'))

        # Office locator by PostGIS radius
        near_qs = search_offices(tenant=self.org_a, lat=10.4910, lng=-66.8535, radius_km=3)
        self.assertEqual(list(near_qs.values_list('code', flat=True)), ['A1'])

        # Tracking search by Cédula/RIF and Reference
        with tenant_context(self.org_a):
            ship = Shipment.objects.create(
                tenant=self.org_a,
                external_reference='REF-ZOOM-99',
                sender_name='Tienda', sender_phone='0414-1',
                recipient_name='Pedro', recipient_phone='0424-2',
                recipient_document='V-20999888',
                origin_address='Chacao', origin_location=self.branch_a1.location,
                destination_address='Catia', destination_location=self.branch_a2.location,
                description='Caja', weight_kg=Decimal('2.00'),
            )

        client = Client()
        r_doc = client.get(reverse('logistics:public_tracking_search'), {'search_type': 'document', 'code': 'V-20999888'})
        self.assertRedirects(r_doc, reverse('logistics:public_tracking_detail', args=[ship.tracking_code]))

        r_ref = client.get(reverse('logistics:public_tracking_search'), {'search_type': 'reference', 'code': 'REF-ZOOM-99'})
        self.assertRedirects(r_ref, reverse('logistics:public_tracking_detail', args=[ship.tracking_code]))

        # Public pages HTTP 200
        self.assertEqual(client.get(reverse('logistics:public_price_calculator')).status_code, 200)
        self.assertEqual(client.get(reverse('logistics:public_office_locator')).status_code, 200)
        self.assertEqual(client.get(reverse('logistics:api_public_offices')).status_code, 200)

    def test_usd_to_bs_conversion_and_pending_recalculation(self):
        """Verify strict 2-decimal USD->Bs. calculation and open shipment recalculation on rate updates."""
        from django.utils import timezone
        from datetime import timedelta
        from logistics.models import ExchangeRate
        from logistics.services.currency import convert_usd_to_bs, recalculate_pending_shipments_bs

        # $50.00 at Bs. 930.0032 = Bs. 46500.16
        self.assertEqual(convert_usd_to_bs(Decimal('50.00'), Decimal('930.0032')), Decimal('46500.16'))

        old_rate = ExchangeRate.objects.create(
            currency_code='USD', rate_date=timezone.localdate() - timedelta(days=1),
            rate=Decimal('50.000000'), source='Test Old',
        )
        new_rate = ExchangeRate.objects.create(
            currency_code='USD', rate_date=timezone.localdate(),
            rate=Decimal('60.000000'), source='Test New',
        )

        with tenant_context(self.org_a):
            open_ship = Shipment.objects.create(
                tenant=self.org_a, status='in_transit',
                sender_name='A', sender_phone='1', recipient_name='B', recipient_phone='2',
                origin_address='Chacao', origin_location=self.branch_a1.location,
                destination_address='Catia', destination_location=self.branch_a2.location,
                description='Open', weight_kg=Decimal('1.00'),
                quoted_price=Decimal('50.00'), exchange_rate=old_rate, exchange_rate_value=old_rate.rate,
            )
            delivered_ship = Shipment.objects.create(
                tenant=self.org_a, status='delivered',
                sender_name='A', sender_phone='1', recipient_name='C', recipient_phone='3',
                origin_address='Chacao', origin_location=self.branch_a1.location,
                destination_address='Catia', destination_location=self.branch_a2.location,
                description='Closed', weight_kg=Decimal('1.00'),
                quoted_price=Decimal('50.00'), exchange_rate=old_rate, exchange_rate_value=old_rate.rate,
            )

        self.assertEqual(open_ship.quoted_price_bs, Decimal('2500.00'))
        self.assertEqual(delivered_ship.quoted_price_bs, Decimal('2500.00'))

        updated = recalculate_pending_shipments_bs(new_rate)
        self.assertEqual(updated, 1)

        open_ship.refresh_from_db()
        delivered_ship.refresh_from_db()
        # Open shipment keeps $50.00 USD and recalculates to Bs. 3000.00
        self.assertEqual(open_ship.quoted_price, Decimal('50.00'))
        self.assertEqual(open_ship.quoted_price_bs, Decimal('3000.00'))
        # Delivered shipment remains frozen at its historical Bs. 2500.00
        self.assertEqual(delivered_ship.quoted_price_bs, Decimal('2500.00'))

    def test_per_branch_operational_system_relay_and_fleet(self):
        """Verify per-branch portal: sent, temporary relay, final receipt, delivery, and branch-scoped drivers/vehicles."""
        with tenant_context(self.org_a):
            branch_a3 = Branch.objects.create(
                tenant=self.org_a, name='Maracay Hub', code='A3', city='Maracay',
                branch_level='primary',
                address='Maracay', location=Point(-67.5958, 10.2469, srid=4326),
            )
            self.driver_a.branch = branch_a3
            self.driver_a.save(update_fields=['branch'])
            self.vehicle_a.home_branch = branch_a3
            self.vehicle_a.save(update_fields=['home_branch'])

            ship = Shipment.objects.create(
                tenant=self.org_a, status='in_transit',
                sender_name='Carlos Méndez', sender_document='V-15482910', sender_phone='0414-000',
                recipient_name='Mariana Delgado', recipient_document='V-24193504', recipient_phone='0412-111',
                origin_branch=self.branch_a1, origin_address='Chacao', origin_location=self.branch_a1.location,
                destination_branch=self.branch_a2, destination_address='Catia', destination_location=self.branch_a2.location,
                description='Paquete Relevo', weight_kg=Decimal('2.00'),
            )

        client = Client()
        self.assertTrue(client.login(username='admin_a', password='Password123!'))

        # 1. Receive at intermediate branch A3 (auto-detects Temporary Relay)
        r_rel = client.post(reverse('logistics:branch_receive_shipment', args=[branch_a3.pk]), {
            'tracking_code': ship.tracking_code,
            'receive_mode': 'auto',
        })
        self.assertEqual(r_rel.status_code, 302)
        ship.refresh_from_db()
        self.assertEqual(ship.status, 'at_relay_branch')
        self.assertEqual(ship.current_branch_id, branch_a3.id)

        # Verify A3 portal shows it in relay tab and lists A3 driver/vehicle
        for tab in ('received', 'relay', 'sent', 'drivers', 'vehicles'):
            resp = client.get(f"{reverse('logistics:branch_portal', args=[branch_a3.pk])}?tab={tab}")
            self.assertEqual(resp.status_code, 200)

        # 2. Dispatch from A3 using A3's driver & vehicle toward destination A2
        r_disp = client.post(reverse('logistics:branch_dispatch_shipment', args=[branch_a3.pk, ship.pk]), {
            'driver_id': str(self.driver_a.id),
            'vehicle_id': str(self.vehicle_a.id),
            'next_branch_id': str(self.branch_a2.id),
        })
        self.assertEqual(r_disp.status_code, 302)
        ship.refresh_from_db()
        self.assertEqual(ship.status, 'out_for_delivery')
        self.assertIsNone(ship.current_branch_id)

        # 3. Receive at final destination branch A2 -> available for pickup, then deliver at counter
        r_fin = client.post(reverse('logistics:branch_receive_shipment', args=[self.branch_a2.pk]), {
            'tracking_code': ship.tracking_code,
            'receive_mode': 'auto',
        })
        self.assertEqual(r_fin.status_code, 302)
        ship.refresh_from_db()
        self.assertEqual(ship.status, 'at_destination_branch')
        self.assertEqual(ship.current_branch_id, self.branch_a2.id)

        r_del = client.post(reverse('logistics:branch_deliver_shipment', args=[self.branch_a2.pk, ship.pk]), {
            'received_by_name': 'Mariana Delgado',
        })
        self.assertEqual(r_del.status_code, 302)
        ship.refresh_from_db()
        self.assertEqual(ship.status, 'delivered')

        # 4. Branch-bound dispatcher can ONLY operate in their assigned branch (A3), not A1
        disp_a3 = User.objects.create_user(
            username='disp_a3', password='Password123!', tenant=self.org_a,
            role='dispatcher', branch=branch_a3,
        )
        self.assertTrue(client.login(username='disp_a3', password='Password123!'))
        self.assertEqual(client.get(reverse('logistics:branch_portal', args=[branch_a3.pk])).status_code, 200)
        denied_resp = client.get(reverse('logistics:branch_portal', args=[self.branch_a1.pk]))
        self.assertRedirects(denied_resp, reverse('logistics:branch_portal', args=[branch_a3.pk]))

    def test_separate_urban_franchise_affiliates_vs_saas_rental(self):
        """Verify strict separation between URBAN franchise branches (shared traceability) and external SaaS rental orgs."""
        self.org_a.organization_type = 'urban_network'
        self.org_a.save(update_fields=['organization_type'])
        self.org_b.organization_type = 'saas_rental'
        self.org_b.save(update_fields=['organization_type'])

        with tenant_context(self.org_a):
            franchise_ltq = Branch.objects.create(
                tenant=self.org_a,
                name='Agencia Los Teques (Aliado)',
                code='URB-LTQ',
                branch_type='franchise',
                franchise_owner_name='Roberto Morales',
                franchise_owner_document='V-14555666',
                franchise_commission_pct=Decimal('18.00'),
                franchise_monthly_fee=Decimal('120.00'),
                state='Miranda',
                city='Los Teques',
                address='Av. Bermúdez, Los Teques',
                location=Point(-67.0432, 10.3445, srid=4326),
            )

        client = Client()
        # Public offices endpoint exposes ONLY URBAN network branches (own + franchise), NEVER SaaS rental org_b!
        pub_resp = client.get(reverse('logistics:api_public_offices'))
        self.assertEqual(pub_resp.status_code, 200)
        codes = [o['code'] for o in pub_resp.json()['offices']]
        self.assertIn('URB-LTQ', codes)
        self.assertIn('A1', codes)
        self.assertNotIn('B1', codes)

        # Super Admin sees separated views: /branches/affiliates/ vs /saas/tenants/
        sa = User.objects.create_superuser(username='sa_sep', password='Password123!', email='sa@test.com', role='super_admin')
        self.assertTrue(client.login(username='sa_sep', password='Password123!'))

        r_dash = client.get(reverse('logistics:dashboard'))
        self.assertEqual(r_dash.status_code, 200)
        self.assertContains(r_dash, 'Agencia Los Teques (Aliado)')
        self.assertContains(r_dash, 'Cargo Beta')

        r_aff = client.get(reverse('logistics:branch_affiliates'))
        self.assertEqual(r_aff.status_code, 200)
        self.assertEqual([b.code for b in r_aff.context['franchise_branches']], ['URB-LTQ'])
        self.assertEqual({b.code for b in r_aff.context['own_branches']}, {'A1', 'A2'})
        self.assertTrue(franchise_ltq.is_franchise)

        r_saas = client.get(reverse('logistics:saas_tenants'))
        self.assertEqual(r_saas.status_code, 200)
        self.assertEqual([o.code_prefix for o in r_saas.context['orgs']], ['BET'])

    def test_branch_manager_strict_privacy_isolation(self):
        """Branch manager (e.g. Barquisimeto) cannot view/edit other branches, their staff/vehicles, or unrelated shipments."""
        with tenant_context(self.org_a):
            bqto_admin = User.objects.create_user(
                username='mgr_a2', password='Password123!', tenant=self.org_a,
                role='company_admin', branch=self.branch_a2,
            )
            a1_driver = User.objects.create_user(
                username='drv_a1_only', password='Password123!', tenant=self.org_a,
                role='driver', branch=self.branch_a1,
            )
            a2_vehicle = Vehicle.objects.create(
                tenant=self.org_a, plate='BQ222ZZ', brand_model='Van A2',
                home_branch=self.branch_a2,
            )
            # Shipment NOT involving branch_a2 (origin=A1, dest=A1, current=A1)
            unrelated_ship = Shipment.objects.create(
                tenant=self.org_a, status='created',
                sender_name='Ana', sender_phone='0414-1', recipient_name='Luis', recipient_phone='0412-2',
                origin_branch=self.branch_a1, origin_address='Chacao', origin_location=self.branch_a1.location,
                destination_branch=self.branch_a1, destination_address='Chacao', destination_location=self.branch_a1.location,
                current_branch=self.branch_a1, description='Privado A1', weight_kg=Decimal('1.00'),
            )
            # Shipment involving branch_a2 (origin=A1 -> dest=A2)
            involved_ship = Shipment.objects.create(
                tenant=self.org_a, status='in_transit',
                sender_name='Pedro', sender_phone='0414-3', recipient_name='Maria', recipient_phone='0412-4',
                origin_branch=self.branch_a1, origin_address='Chacao', origin_location=self.branch_a1.location,
                destination_branch=self.branch_a2, destination_address='Catia', destination_location=self.branch_a2.location,
                description='Para A2', weight_kg=Decimal('1.00'),
            )

        client = Client()
        self.assertTrue(client.login(username='mgr_a2', password='Password123!'))

        # Cannot access global branch/affiliate/tariff management
        self.assertEqual(client.get(reverse('logistics:branch_list')).status_code, 302)
        self.assertEqual(client.get(reverse('logistics:branch_affiliates')).status_code, 302)
        self.assertEqual(client.get(reverse('logistics:branch_edit', args=[self.branch_a1.pk])).status_code, 302)
        self.assertEqual(client.get(reverse('logistics:tariff_list')).status_code, 302)

        # Vehicles & Users lists show ONLY own branch (A2); cannot edit A1's vehicle or driver
        r_vehs = client.get(reverse('logistics:vehicle_list'))
        self.assertEqual([v.plate for v in r_vehs.context['vehicles']], ['BQ222ZZ'])
        self.assertEqual(client.get(reverse('logistics:vehicle_edit', args=[self.vehicle_a.pk])).status_code, 302)

        r_users = client.get(reverse('logistics:user_list'))
        self.assertEqual([u.username for u in r_users.context['users']], ['mgr_a2'])
        self.assertEqual(client.get(reverse('logistics:user_edit', args=[a1_driver.pk])).status_code, 302)

        # Shipments: sees involved_ship, CANNOT view/PDF/update unrelated_ship
        r_ships = client.get(reverse('logistics:shipment_list'))
        self.assertEqual([s.id for s in r_ships.context['shipments']], [involved_ship.id])
        self.assertEqual(client.get(reverse('logistics:shipment_detail', args=[involved_ship.pk])).status_code, 200)
        self.assertEqual(client.get(reverse('logistics:shipment_detail', args=[unrelated_ship.pk])).status_code, 302)
        self.assertEqual(client.get(reverse('logistics:shipment_label_pdf', args=[unrelated_ship.pk])).status_code, 302)
        r_upd = client.post(
            reverse('logistics:api_update_shipment_status', args=[unrelated_ship.pk]),
            data=json.dumps({'status': 'delivered'}),
            content_type='application/json',
        )
        self.assertEqual(r_upd.status_code, 403)

    def test_fiscal_invoice_lifecycle_no_delete_audit_annul_reissue_and_pdf(self):
        """
        Verify complete Venezuelan fiscal invoice lifecycle:
        - Auto-issued on shipment registration with sequential FAC- & Control numbers + valid PDF.
        - Hard-blocked from deletion (instance.delete() & queryset.delete() raise PermissionDenied).
        - Editable ONLY with mandatory reason -> logs exact before/after diffs & updates 3% IGTF.
        - Annulled (state='cancel') with mandatory reason -> preserved, uneditable, PDF renders, supports reissue.
        - Strict branch privacy on /invoices/ and /invoices/<pk>/.
        """
        with tenant_context(self.org_a):
            taq_a1 = User.objects.create_user(
                username='taq_inv_a1', password='Password123!', tenant=self.org_a,
                role='dispatcher', branch=self.branch_a1,
            )
            taq_a2 = User.objects.create_user(
                username='taq_inv_a2', password='Password123!', tenant=self.org_a,
                role='dispatcher', branch=self.branch_a2,
            )

        client = Client()
        self.assertTrue(client.login(username='taq_inv_a1', password='Password123!'))

        # 1. Create shipment via POST -> automatically generates Fiscal Invoice
        resp = client.post(reverse('logistics:shipment_create'), {
            'shipping_scope': 'national',
            'payment_modality': 'prepaid',
            'delivery_modality': 'pickup_office',
            'package_type': 'merchandise',
            'service_level': 'standard',
            'origin_branch': self.branch_a1.pk,
            'destination_branch': self.branch_a1.pk,
            'origin_lat': '10.488',
            'origin_lng': '-66.854',
            'dest_lat': '10.488',
            'dest_lng': '-66.854',
            'sender_name': 'Carlos Eduardo Méndez',
            'sender_document': 'V-15482910',
            'sender_phone': '0414-210-3344',
            'recipient_name': 'Mariana Sofía Delgado',
            'recipient_document': 'V-24193504',
            'recipient_phone': '0424-882-1904',
            'description': 'Documentos legales',
            'weight_kg': '2.00',
            'pieces_count': '1',
            'declared_value': '50.00',
            'payment_method': 'pago_movil',
        })
        self.assertEqual(resp.status_code, 302)

        with tenant_context(self.org_a):
            ship = Shipment.objects.get(sender_document='V-15482910')
            inv = ship.active_invoice
            self.assertIsNotNone(inv)
            self.assertTrue(inv.invoice_number.startswith('FAC-'))
            self.assertTrue(inv.control_number.startswith('00-'))
            self.assertEqual(inv.state, 'paid')
            self.assertEqual(inv.igtf_usd, Decimal('0.00'))
            self.assertEqual(inv.audit_logs.filter(action='created').count(), 1)

            # 2. Hard No-Delete Rule (instance & queryset + audit log)
            with self.assertRaises(PermissionDenied):
                inv.delete()
            with self.assertRaises(PermissionDenied):
                Invoice.objects.filter(pk=inv.pk).delete()
            with self.assertRaises(PermissionDenied):
                inv.audit_logs.all().delete()

        # 3. PDF Generation
        pdf_resp = client.get(reverse('logistics:invoice_pdf', args=[inv.pk]))
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertEqual(pdf_resp['Content-Type'], 'application/pdf')
        self.assertTrue(pdf_resp.content.startswith(b'%PDF'))

        # 4. Edit without reason is rejected; edit WITH reason updates IGTF (3%) and writes audit diff
        r_no_reason = client.post(reverse('logistics:invoice_edit', args=[inv.pk]), {
            'client_name': 'Carlos Eduardo Méndez',
            'client_document': 'V-15482999',
            'client_phone': '0414-210-3344',
            'client_address': 'Caracas',
            'payment_method': 'usd_cash',
            'notes': 'Pago en efectivo divisas',
            'edit_reason': '',
        })
        self.assertEqual(r_no_reason.status_code, 200)
        inv.refresh_from_db()
        self.assertEqual(inv.client_document, 'V-15482910')

        old_total = inv.total_usd
        r_edit = client.post(reverse('logistics:invoice_edit', args=[inv.pk]), {
            'client_name': 'Carlos Eduardo Méndez',
            'client_document': 'V-15482999',
            'client_phone': '0414-210-3344',
            'client_address': 'Caracas',
            'payment_method': 'usd_cash',
            'notes': 'Pago en efectivo divisas',
            'edit_reason': 'Corrección de cédula y cambio de pago a divisas',
        })
        self.assertRedirects(r_edit, reverse('logistics:invoice_detail', args=[inv.pk]))
        inv.refresh_from_db()
        self.assertEqual(inv.client_document, 'V-15482999')
        self.assertEqual(inv.payment_method, 'usd_cash')
        self.assertGreater(inv.igtf_usd, Decimal('0.00'))
        self.assertGreater(inv.total_usd, old_total)
        edit_log = inv.audit_logs.filter(action='edited').first()
        self.assertIsNotNone(edit_log)
        self.assertIn('client_document', edit_log.changes_json)
        self.assertIn('payment_method', edit_log.changes_json)
        self.assertIn('Corrección de cédula', inv.history_invoice)

        # 5. Annul invoice with mandatory reason -> preserved as 'cancel', cannot edit anymore, PDF works, reissue creates replacement
        r_cancel = client.post(reverse('logistics:invoice_cancel', args=[inv.pk]), {
            'cancellation_reason': 'Cliente solicitó facturación a nombre del titular',
        })
        self.assertRedirects(r_cancel, reverse('logistics:invoice_detail', args=[inv.pk]))
        inv.refresh_from_db()
        self.assertEqual(inv.state, 'cancel')
        self.assertTrue(inv.is_cancelled)
        self.assertFalse(inv.can_edit)
        self.assertEqual(inv.audit_logs.filter(action='cancelled').count(), 1)
        # Cancelled invoice PDF still generates cleanly (with ANULADA watermark)
        pdf_cancel = client.get(reverse('logistics:invoice_pdf', args=[inv.pk]))
        self.assertEqual(pdf_cancel.status_code, 200)
        self.assertTrue(pdf_cancel.content.startswith(b'%PDF'))

        # Reissue replacement invoice
        r_reissue = client.post(reverse('logistics:invoice_reissue', args=[inv.pk]), {
            'payment_method': 'pago_movil',
            'reissue_reason': 'Reemisión fiscal corregida',
        })
        self.assertEqual(r_reissue.status_code, 302)
        with tenant_context(self.org_a):
            new_inv = ship.active_invoice
            self.assertNotEqual(new_inv.pk, inv.pk)
            self.assertEqual(new_inv.affected_invoice_id, inv.pk)
            self.assertEqual(new_inv.state, 'paid')

        # 6. Branch privacy: taq_a2 (branch_a2) CANNOT view or download PDF for branch_a1-only invoice
        self.assertTrue(client.login(username='taq_inv_a2', password='Password123!'))
        self.assertEqual(client.get(reverse('logistics:invoice_detail', args=[new_inv.pk])).status_code, 302)
        self.assertEqual(client.get(reverse('logistics:invoice_pdf', args=[new_inv.pk])).status_code, 302)

    def test_package_edit_allowed_only_in_created_phase_and_syncs_invoice(self):
        """
        Strict operational rule:
        - While status == 'created' (Registrado en Taquilla), package can be edited with reason & syncs active invoice.
        - Once status moves beyond 'created' (e.g. 'in_transit' / 'assigned' / 'delivered'), package editing is BLOCKED.
        """
        with tenant_context(self.org_a):
            taq = User.objects.create_user(
                username='taq_lock', password='Password123!', tenant=self.org_a,
                role='dispatcher', branch=self.branch_a1,
            )
            ship = Shipment.objects.create(
                tenant=self.org_a,
                status='created',
                payment_modality='prepaid',
                delivery_modality='pickup_office',
                sender_name='Pedro Pérez',
                sender_document='V-12000111',
                sender_phone='0414-111-2233',
                recipient_name='Luisa Gómez',
                recipient_document='V-19000222',
                recipient_phone='0412-333-4455',
                origin_branch=self.branch_a1,
                origin_address=self.branch_a1.address,
                origin_location=self.branch_a1.location,
                destination_branch=self.branch_a2,
                destination_address=self.branch_a2.address,
                destination_location=self.branch_a2.location,
                description='Repuestos',
                weight_kg=Decimal('1.00'),
                declared_value=Decimal('50.00'),
            )
            from logistics.services.invoicing import create_invoice_for_shipment
            inv = create_invoice_for_shipment(ship, user=taq, payment_method='pago_movil')

        client = Client()
        self.assertTrue(client.login(username='taq_lock', password='Password123!'))

        # 1. Editable while status == 'created'
        self.assertTrue(ship.is_editable)
        self.assertEqual(client.get(reverse('logistics:shipment_edit', args=[ship.pk])).status_code, 200)
        old_inv_total = inv.total_usd

        r_edit = client.post(reverse('logistics:shipment_edit', args=[ship.pk]), {
            'sender_name': 'Pedro Pérez',
            'sender_document': 'V-12000111',
            'sender_phone': '0414-111-2233',
            'recipient_name': 'Luisa Gómez',
            'recipient_document': 'V-19000222',
            'recipient_phone': '0412-333-4455',
            'destination_branch': self.branch_a2.pk,
            'payment_modality': 'prepaid',
            'description': 'Repuestos de freno',
            'weight_kg': '6.00',
            'pieces_count': '2',
            'declared_value': '100.00',
            'edit_reason': 'Corrección de peso en balanza de taquilla antes de despacho',
        })
        self.assertRedirects(r_edit, reverse('logistics:shipment_detail', args=[ship.pk]))
        ship.refresh_from_db()
        inv.refresh_from_db()
        self.assertEqual(ship.weight_kg, Decimal('6.00'))
        self.assertEqual(inv.weight_kg, Decimal('6.00'))
        self.assertGreater(inv.total_usd, old_inv_total)
        self.assertEqual(inv.audit_logs.filter(action='synced_shipment').count(), 1)

        # 2. Once package moves out of initial phase ('in_transit'), edits are STRICTLY BLOCKED
        ship.status = 'in_transit'
        ship.save(update_fields=['status'])
        self.assertFalse(ship.is_editable)

        r_blocked_get = client.get(reverse('logistics:shipment_edit', args=[ship.pk]))
        self.assertRedirects(r_blocked_get, reverse('logistics:shipment_detail', args=[ship.pk]))

        r_blocked_post = client.post(reverse('logistics:shipment_edit', args=[ship.pk]), {
            'sender_name': 'Hack',
            'weight_kg': '1.00',
            'edit_reason': 'Intento tardío',
        })
        self.assertRedirects(r_blocked_post, reverse('logistics:shipment_detail', args=[ship.pk]))
        ship.refresh_from_db()
        self.assertEqual(ship.sender_name, 'Pedro Pérez')
        self.assertEqual(ship.weight_kg, Decimal('6.00'))

    def test_hub_and_spoke_branch_hierarchy_and_routing(self):
        """
        Verify Principal -> Primaria (Centro de Distribución / Acopio) -> Secundaria (Oficina Pequeña)
        hierarchy, automatic Centro de Acopio flags, Hub & Spoke next-hop routing, and branch filters.
        """
        with tenant_context(self.org_a):
            ccs = Branch.objects.create(
                tenant=self.org_a, name='Principal CCS', code='HS-CCS',
                branch_type='own', branch_level='principal', region='capital',
                state='Distrito Capital', city='Caracas', address='Chacao',
                location=Point(-66.8535, 10.4910, srid=4326),
            )
            bqto = Branch.objects.create(
                tenant=self.org_a, name='Centro Distribución BQTO', code='HS-BQTO',
                branch_type='own', branch_level='primary', region='centro_occidental',
                parent_hub=ccs, state='Lara', city='Barquisimeto', address='Av. Lara',
                location=Point(-69.3474, 10.0678, srid=4326),
            )
            sfe = Branch.objects.create(
                tenant=self.org_a, name='Agencia San Felipe', code='HS-SFE',
                branch_type='own', branch_level='secondary', region='centro_occidental',
                parent_hub=bqto, state='Yaracuy', city='San Felipe', address='Av. Libertador',
                location=Point(-68.7425, 10.3399, srid=4326),
            )
            bna = Branch.objects.create(
                tenant=self.org_a, name='Centro Distribución Barcelona', code='HS-BNA',
                branch_type='own', branch_level='primary', region='nor_oriental',
                parent_hub=ccs, state='Anzoátegui', city='Barcelona', address='Av. Intercomunal',
                location=Point(-64.6862, 10.1362, srid=4326),
            )
            mat = Branch.objects.create(
                tenant=self.org_a, name='Agencia Maturín', code='HS-MAT',
                branch_type='own', branch_level='secondary', region='nor_oriental',
                parent_hub=bna, state='Monagas', city='Maturín', address='Av. Bolívar',
                location=Point(-63.1832, 9.7457, srid=4326),
            )

        # Auto-enforced Centro de Acopio & Hub flags
        self.assertTrue(ccs.is_hub)
        self.assertTrue(ccs.is_collection_center)
        self.assertTrue(bqto.is_collection_center)
        self.assertFalse(sfe.is_collection_center)

        # Hub & Spoke next-hop routing: San Felipe -> Barquisimeto -> Barcelona -> Maturín
        self.assertEqual(sfe.get_recommended_next_hop(mat).id, bqto.id)
        self.assertEqual(bqto.get_recommended_next_hop(mat).id, bna.id)
        self.assertEqual(bna.get_recommended_next_hop(mat).id, mat.id)
        self.assertIsNone(mat.get_recommended_next_hop(mat))

        # SuperAdmin filtering on /branches/ by level & Centro de Acopio
        sa = User.objects.create_superuser(username='sa_hub', password='Password123!', email='sahub@test.com', role='super_admin')
        client = Client()
        self.assertTrue(client.login(username='sa_hub', password='Password123!'))
        session = client.session
        session['active_tenant_id'] = self.org_a.id
        session.save()

        r_prim = client.get(reverse('logistics:branch_list') + '?level=primary')
        self.assertEqual(r_prim.status_code, 200)
        self.assertEqual({b.code for b in r_prim.context['branches']}, {'HS-BQTO', 'HS-BNA'})

        r_acopio = client.get(reverse('logistics:branch_list') + '?level=acopio')
        self.assertEqual(r_acopio.status_code, 200)
        self.assertEqual({b.code for b in r_acopio.context['branches']}, {'HS-CCS', 'HS-BQTO', 'HS-BNA'})

        # Public offices endpoint exposes branch_level & is_collection_center
        r_pub = client.get(reverse('logistics:api_public_offices'))
        self.assertEqual(r_pub.status_code, 200)
        by_code = {o['code']: o for o in r_pub.json()['offices']}
        self.assertEqual(by_code['HS-CCS']['branch_level'], 'principal')
        self.assertTrue(by_code['HS-BQTO']['is_collection_center'])
        self.assertEqual(by_code['HS-SFE']['branch_level'], 'secondary')

    def test_secondary_same_state_60km_and_nearby_50km_hub_rules(self):
        """
        Verify strict Secondary dispatch & routing rules:
        - Different state -> direct BLOCKED, routes to parent Centro de Acopio.
        - Same state & > 60 km (Maracay -> San Casimiro) -> direct BLOCKED, routes to Centro de Acopio within <= 50 km of destination.
        - Same state & <= 60 km with closer Centro de Acopio (<= 50 km of dest) -> recommends that Centro de Acopio.
        - Same state & <= 60 km without closer Centro de Acopio -> direct ALLOWED.
        """
        with tenant_context(self.org_a):
            # Centro de Acopio Primaria near San Casimiro (~32 km away)
            hub_sjm = Branch.objects.create(
                tenant=self.org_a, name='Agencia San Juan Hub', code='AR-HUB',
                branch_type='own', branch_level='primary', region='los_llanos',
                state='Guárico', city='San Juan', address='Av. Bolívar',
                location=Point(-67.3538, 9.9115, srid=4326),
            )
            # Maracay (Aragua) -> San Casimiro (Aragua): ~68 km (> 60 km, same state!)
            mcy = Branch.objects.create(
                tenant=self.org_a, name='Agencia Maracay Test', code='AR-MCY',
                branch_type='own', branch_level='secondary', region='central',
                parent_hub=hub_sjm, state='Aragua', city='Maracay', address='Centro',
                location=Point(-67.5958, 10.2469, srid=4326),
            )
            sancas = Branch.objects.create(
                tenant=self.org_a, name='Agencia San Casimiro', code='AR-SCAS',
                branch_type='own', branch_level='secondary', region='central',
                parent_hub=hub_sjm, state='Aragua', city='San Casimiro', address='Centro',
                location=Point(-67.0150, 10.0020, srid=4326),
            )
            # Turmero (Aragua): ~14 km from Maracay (same state, <= 60 km, no closer hub)
            turm = Branch.objects.create(
                tenant=self.org_a, name='Agencia Turmero', code='AR-TUR',
                branch_type='own', branch_level='secondary', region='central',
                parent_hub=hub_sjm, state='Aragua', city='Turmero', address='Centro',
                location=Point(-67.4740, 10.2280, srid=4326),
            )

        # 1. Maracay -> San Casimiro (same state, > 60 km): direct BLOCKED, routed to hub_sjm (<= 50 km of San Casimiro)
        eval_far = mcy.evaluate_hub_and_spoke_route(sancas)
        self.assertFalse(eval_far['direct_allowed'])
        self.assertGreater(eval_far['distance_km'], Decimal('60.00'))
        self.assertEqual(eval_far['next_hop'].id, hub_sjm.id)
        ok_far, err_far = mcy.validate_dispatch_target(sancas)
        self.assertFalse(ok_far)
        self.assertIn('60 km', err_far)

        # 2. Maracay -> Turmero (same state, <= 60 km, hub_sjm is ~37 km > 14 km): direct ALLOWED
        eval_near = mcy.evaluate_hub_and_spoke_route(turm)
        self.assertTrue(eval_near['direct_allowed'])
        self.assertTrue(eval_near['is_direct'])
        self.assertEqual(eval_near['next_hop'].id, turm.id)
        ok_near, _ = mcy.validate_dispatch_target(turm)
        self.assertTrue(ok_near)

        # 3. Different state (Maracay Aragua -> branch_a2 Distrito Capital): direct BLOCKED
        ok_diff, err_diff = mcy.validate_dispatch_target(self.branch_a2)
        self.assertFalse(ok_diff)
        self.assertIn('mismo estado', err_diff)







