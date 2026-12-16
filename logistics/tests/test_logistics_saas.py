import json
from decimal import Decimal
from unittest.mock import patch
from logistics.utils.geo import GeoPoint as Point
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
        self.assertIsNotNone(ship.recipient_notified_at)

        # Missing tracking code / ID verification must be rejected
        r_bad = client.post(reverse('logistics:branch_deliver_shipment', args=[self.branch_a2.pk, ship.pk]), {
            'received_by_name': 'Mariana Delgado',
        })
        self.assertEqual(r_bad.status_code, 302)
        ship.refresh_from_db()
        self.assertEqual(ship.status, 'at_destination_branch')

        r_del = client.post(reverse('logistics:branch_deliver_shipment', args=[self.branch_a2.pk, ship.pk]), {
            'verify_tracking_code': ship.tracking_code,
            'verify_recipient_document': ship.recipient_document,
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
            branch_a3_priv = Branch.objects.create(
                tenant=self.org_a, name='Agencia Tercera Privada', code='PRIV-A3',
                city='Mérida', state='Mérida', address='Centro',
                location=Point(-71.1500, 8.5900, srid=4326),
            )
            taq_a1 = User.objects.create_user(
                username='taq_inv_a1', password='Password123!', tenant=self.org_a,
                role='dispatcher', branch=self.branch_a1,
            )
            taq_a2 = User.objects.create_user(
                username='taq_inv_a2', password='Password123!', tenant=self.org_a,
                role='dispatcher', branch=branch_a3_priv,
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
            'destination_branch': self.branch_a2.pk,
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

    def test_warehouse_custodian_transshipment_and_damage_rejection(self):
        """
        End-to-end chain-of-custody test for Depositario (`warehouse`) role:
        - Leg 1: Calabozo -> Carlos -> Maracay (driver arrival report does NOT transfer custody).
        - Driver cannot spoof delivery of pickup_office shipment; dispatcher cannot sign warehouse receipt.
        - Depositario Maracay inspects & signs Leg 1 -> transship Leg 2 with Manuel -> Maracaibo.
        - Damaged arrival rejected by Depositario Maracaibo -> rejected_damaged + automatic return leg.
        """
        from logistics.models import ShipmentLeg
        from logistics.services.custody import (
            dispatch_shipment_leg,
            driver_report_branch_arrival,
            warehouse_inspect_and_receive,
        )

        with tenant_context(self.org_a):
            b_calabozo = Branch.objects.create(
                tenant=self.org_a, name='Agencia Calabozo', code='TEST-CLZ',
                branch_type='own', branch_level='primary', region='llanos',
                state='Guárico', city='Calabozo', address='Av. Octavio Viana',
                location=Point(-67.4293, 8.9242, srid=4326),
            )
            b_maracay = Branch.objects.create(
                tenant=self.org_a, name='Agencia Maracay', code='TEST-MCY',
                branch_type='own', branch_level='primary', region='central',
                state='Aragua', city='Maracay', address='Av. Bolívar',
                location=Point(-67.5958, 10.2469, srid=4326),
            )
            b_maracaibo = Branch.objects.create(
                tenant=self.org_a, name='Agencia Maracaibo', code='TEST-MCBO',
                branch_type='own', branch_level='primary', region='zuliana',
                state='Zulia', city='Maracaibo', address='Av. Bella Vista',
                location=Point(-71.6125, 10.6427, srid=4326),
            )
            carlos = User.objects.create_user(
                username='carlos_clz_test', password='x', first_name='Carlos',
                tenant=self.org_a, role='driver', branch=b_calabozo,
            )
            manuel = User.objects.create_user(
                username='manuel_mcy_test', password='x', first_name='Manuel',
                tenant=self.org_a, role='driver', branch=b_maracay,
            )
            dep_mcy = User.objects.create_user(
                username='dep_mcy_test', password='x', first_name='Luis', last_name='Depósito',
                tenant=self.org_a, role='warehouse', branch=b_maracay,
            )
            dep_mcbo = User.objects.create_user(
                username='dep_mcbo_test', password='x', first_name='Ana', last_name='Depósito',
                tenant=self.org_a, role='warehouse', branch=b_maracaibo,
            )
            taquilla_mcy = User.objects.create_user(
                username='taq_mcy_test', password='x', first_name='Taquilla',
                tenant=self.org_a, role='dispatcher', branch=b_maracay,
            )

            ship = Shipment.objects.create(
                tenant=self.org_a,
                sender_name='Remitente Calabozo', sender_phone='0414-0000001',
                recipient_name='Destinatario Maracaibo', recipient_phone='0414-0000002',
                delivery_modality='pickup_office',
                origin_branch=b_calabozo, origin_address='Calabozo',
                origin_location=b_calabozo.location,
                destination_branch=b_maracaibo, destination_address='Maracaibo',
                destination_location=b_maracaibo.location,
                current_branch=b_calabozo,
                description='Repuesto delicado', weight_kg=Decimal('3.00'),
            )

            # 1. Leg #1: Calabozo -> Maracay with Carlos
            leg1 = dispatch_shipment_leg(
                shipment=ship, from_branch=b_calabozo, to_branch=b_maracay,
                driver=carlos, actor=self.admin_a,
            )
            self.assertEqual(leg1.leg_number, 1)
            self.assertEqual(leg1.status, 'in_transit')
            ship.refresh_from_db()
            self.assertIsNone(ship.current_branch)
            self.assertEqual(ship.target_branch_id, b_maracay.id)

            # 2. Carlos reports dock arrival — STILL NOT RECEIVED until Depositario signs!
            driver_report_branch_arrival(shipment=ship, driver_user=carlos, note='Llegué al andén')
            leg1.refresh_from_db()
            ship.refresh_from_db()
            self.assertEqual(leg1.status, 'driver_arrived')
            self.assertIsNone(ship.current_branch)
            self.assertNotEqual(ship.status, 'at_relay_branch')

            # 3. Taquilla (dispatcher) CANNOT sign warehouse reception
            with self.assertRaises(PermissionDenied):
                warehouse_inspect_and_receive(
                    shipment=ship, branch=b_maracay, custodian_user=taquilla_mcy,
                    condition_status='good',
                )

            # 4. Depositario Maracay inspects & signs Leg #1 as good -> enters relay custody
            res1 = warehouse_inspect_and_receive(
                shipment=ship, branch=b_maracay, custodian_user=dep_mcy,
                condition_status='good', inspection_notes='Caja intacta',
            )
            self.assertEqual(res1['action'], 'received_relay')
            leg1.refresh_from_db()
            ship.refresh_from_db()
            self.assertEqual(leg1.status, 'received_ok')
            self.assertEqual(leg1.received_by_id, dep_mcy.id)
            self.assertEqual(ship.status, 'at_relay_branch')
            self.assertEqual(ship.current_branch_id, b_maracay.id)

            # 5. Transshipment Leg #2: Maracay -> Maracaibo with Manuel
            leg2 = dispatch_shipment_leg(
                shipment=ship, from_branch=b_maracay, to_branch=b_maracaibo,
                driver=manuel, actor=dep_mcy,
            )
            self.assertEqual(leg2.leg_number, 2)
            self.assertEqual(leg2.driver_id, manuel.id)
            ship.refresh_from_db()
            self.assertEqual(ship.target_branch_id, b_maracaibo.id)

            # 6. Depositario Maracaibo inspects & REJECTS damaged package -> automatic return leg
            res2 = warehouse_inspect_and_receive(
                shipment=ship, branch=b_maracaibo, custodian_user=dep_mcbo,
                condition_status='damaged', inspection_notes='Caja aplastada y húmeda al bajar del camión',
            )
            self.assertEqual(res2['action'], 'rejected_and_returning')
            leg2.refresh_from_db()
            ship.refresh_from_db()
            self.assertEqual(leg2.status, 'rejected_damaged')
            self.assertEqual(leg2.received_by_id, dep_mcbo.id)
            self.assertEqual(ship.status, 'damaged_return')
            self.assertEqual(ShipmentLeg.all_objects.filter(shipment=ship, is_return_leg=True).count(), 1)

        # 7. Warehouse portal HTTP 200 for Depositario
        w_client = Client()
        w_client.force_login(dep_mcy)
        resp = w_client.get(reverse('logistics:warehouse_portal'))
        self.assertEqual(resp.status_code, 200)

    def test_multi_piece_weight_sum_and_missing_piece_detection(self):
        """
        Verify multi-piece billing & individual piece custody:
        - Juan sends 2 pieces: P1 (1.00 kg) + P2 (3.00 kg) -> total weight = 4.00 kg.
        - Only P1 arrives at destination warehouse -> Depositario unchecks P2 ->
          P1 is marked received_ok and P2 (3.00 kg) is flagged missing ('Extraviado / Faltante').
        """
        from logistics.models import ShipmentPiece
        from logistics.services.custody import dispatch_shipment_leg, warehouse_inspect_and_receive

        with tenant_context(self.org_a):
            taq = User.objects.create_user(
                username='taq_mp_a1', password='Password123!', tenant=self.org_a,
                role='dispatcher', branch=self.branch_a1,
            )
            drv = User.objects.create_user(
                username='drv_mp_a1', password='Password123!', first_name='Carlos',
                tenant=self.org_a, role='driver', branch=self.branch_a1,
            )
            dep_dest = User.objects.create_user(
                username='dep_mp_a2', password='Password123!', first_name='Pedro',
                tenant=self.org_a, role='warehouse', branch=self.branch_a2,
            )

        client = Client()
        self.assertTrue(client.login(username='taq_mp_a1', password='Password123!'))

        resp = client.post(reverse('logistics:shipment_create'), {
            'shipping_scope': 'national',
            'payment_modality': 'prepaid',
            'delivery_modality': 'pickup_office',
            'package_type': 'merchandise',
            'service_level': 'standard',
            'origin_branch': self.branch_a1.pk,
            'destination_branch': self.branch_a2.pk,
            'sender_name': 'Juan Pérez',
            'sender_document': 'V-19001122',
            'sender_phone': '0414-1112233',
            'recipient_name': 'María Gómez',
            'recipient_document': 'V-22003344',
            'recipient_phone': '0424-4445566',
            'description': 'Dos cajas de repuestos',
            'declared_value': '80.00',
            'payment_method': 'pago_movil',
            'piece_weight[]': ['1.00', '3.00'],
            'piece_description[]': ['Caja pequeña', 'Caja grande'],
        })
        self.assertEqual(resp.status_code, 302)

        with tenant_context(self.org_a):
            ship = Shipment.objects.get(sender_document='V-19001122')
            self.assertEqual(ship.pieces_count, 2)
            self.assertEqual(ship.weight_kg, Decimal('4.00'))
            pieces = list(ShipmentPiece.objects.filter(shipment=ship).order_by('piece_number'))
            self.assertEqual(len(pieces), 2)
            p1, p2 = pieces[0], pieces[1]
            self.assertEqual(p1.weight_kg, Decimal('1.00'))
            self.assertEqual(p2.weight_kg, Decimal('3.00'))

            # Dispatch from branch_a1 -> branch_a2
            dispatch_shipment_leg(
                shipment=ship, from_branch=self.branch_a1, to_branch=self.branch_a2,
                driver=drv, actor=self.admin_a,
            )
            # Only P1 (1.00 kg) physically arrives; P2 (3.00 kg) is missing!
            res = warehouse_inspect_and_receive(
                shipment=ship, branch=self.branch_a2, custodian_user=dep_dest,
                condition_status='good',
                received_piece_ids=[p1.id],
            )
            self.assertEqual(len(res['missing_pieces']), 1)
            self.assertEqual(res['missing_pieces'][0].id, p2.id)
            p1.refresh_from_db()
            p2.refresh_from_db()
            self.assertEqual(p1.status, 'received_ok')
            self.assertEqual(p2.status, 'missing')
            self.assertIn('FALTANTE', p2.inspection_notes)
            self.assertEqual(res['leg'].status, 'received_observation')
            self.assertIn('3.00 kg', res['leg'].inspection_notes)

    def test_batch_manifest_pre_trip_check_and_multi_relay_handoff(self):
        """
        End-to-end batch relay manifest test:
        - Pablo (Depositario Charallave) groups 2 different clients' packages into MAN-00001 for Diana (driver) -> Caracas.
        - Diana CANNOT start the trip if she only checks 1 of 2 packages.
        - Diana checks both packages inside the vehicle -> trip begins (in_transit).
        - Diana arrives at Caracas dock -> reports arrival (driver_arrived) -> still not released.
        - Fabiola (Depositario Caracas) verifies both packages -> MAN-00001 completed -> Diana's obligation fulfilled.
        - Fabiola groups the packages into MAN-00002 for Ramón (driver) -> Valencia -> Ramón checks & starts trip.
        """
        from django.core.exceptions import ValidationError
        from logistics.models import DispatchManifest
        from logistics.services.custody import (
            create_dispatch_manifest,
            driver_confirm_manifest_departure,
            driver_report_manifest_arrival,
            warehouse_receive_manifest,
        )

        with tenant_context(self.org_a):
            b_ccs = Branch.objects.create(
                tenant=self.org_a, name='Agencia Principal Caracas', code='TST-CCS',
                branch_type='own', branch_level='principal', region='capital',
                state='Distrito Capital', city='Caracas', address='Chacao',
                location=Point(-66.8535, 10.4910, srid=4326),
            )
            b_chv = Branch.objects.create(
                tenant=self.org_a, name='Agencia Charallave', code='TST-CHV',
                branch_type='own', branch_level='secondary', region='capital',
                parent_hub=b_ccs, state='Miranda', city='Charallave', address='Centro',
                location=Point(-66.8572, 10.2425, srid=4326),
            )
            b_vln = Branch.objects.create(
                tenant=self.org_a, name='Agencia Valencia', code='TST-VLN',
                branch_type='own', branch_level='primary', region='central',
                parent_hub=b_ccs, state='Carabobo', city='Valencia', address='Zona Industrial',
                location=Point(-67.9972, 10.1579, srid=4326),
            )
            pablo = User.objects.create_user(
                username='pablo_chv_t', password='x', first_name='Pablo', last_name='Briceño',
                tenant=self.org_a, role='warehouse', branch=b_chv,
            )
            diana = User.objects.create_user(
                username='diana_chv_t', password='x', first_name='Diana', last_name='Acosta',
                tenant=self.org_a, role='driver', branch=b_chv,
            )
            fabiola = User.objects.create_user(
                username='fabiola_ccs_t', password='x', first_name='Fabiola', last_name='Delgado',
                tenant=self.org_a, role='warehouse', branch=b_ccs,
            )
            ramon = User.objects.create_user(
                username='ramon_ccs_t', password='x', first_name='Ramón', last_name='Pacheco',
                tenant=self.org_a, role='driver', branch=b_ccs,
            )
            s1 = Shipment.objects.create(
                tenant=self.org_a, sender_name='Cliente A', sender_phone='0414-1',
                recipient_name='Dest A', recipient_phone='0414-2', delivery_modality='pickup_office',
                origin_branch=b_chv, origin_address='Charallave', origin_location=b_chv.location,
                destination_branch=b_vln, destination_address='Valencia', destination_location=b_vln.location,
                current_branch=b_chv, description='Caja A', weight_kg=Decimal('2.00'),
            )
            s2 = Shipment.objects.create(
                tenant=self.org_a, sender_name='Cliente B', sender_phone='0414-3',
                recipient_name='Dest B', recipient_phone='0414-4', delivery_modality='pickup_office',
                origin_branch=b_chv, origin_address='Charallave', origin_location=b_chv.location,
                destination_branch=b_vln, destination_address='Valencia', destination_location=b_vln.location,
                current_branch=b_chv, description='Caja B', weight_kg=Decimal('1.50'),
            )

            # 1. Pablo organizes MAN-1 for Diana (Charallave -> Caracas)
            m1 = create_dispatch_manifest(
                from_branch=b_chv, to_branch=b_ccs, driver=diana, shipments=[s1, s2], actor=pablo,
            )
            self.assertEqual(m1.status, 'pending_driver_check')
            legs_m1 = list(m1.legs.order_by('id'))
            self.assertEqual(len(legs_m1), 2)

            # 2. Diana CANNOT start trip with only 1 of 2 packages checked
            with self.assertRaises(ValidationError):
                driver_confirm_manifest_departure(
                    manifest=m1, driver_user=diana, checked_leg_ids=[legs_m1[0].id],
                )

            # 3. Diana checks ALL packages inside vehicle -> trip starts
            driver_confirm_manifest_departure(
                manifest=m1, driver_user=diana, checked_leg_ids=[l.id for l in legs_m1],
            )
            m1.refresh_from_db()
            self.assertEqual(m1.status, 'in_transit')
            self.assertIsNotNone(m1.driver_confirmed_at)

            # 4. Diana arrives at Caracas dock -> still NOT fulfilled until Fabiola verifies
            driver_report_manifest_arrival(manifest=m1, driver_user=diana)
            m1.refresh_from_db()
            self.assertEqual(m1.status, 'driver_arrived')
            self.assertFalse(m1.is_driver_fulfilled)

            # 5. Fabiola (Depositario Caracas) verifies both packages -> Diana's obligation fulfilled!
            res = warehouse_receive_manifest(
                manifest=m1, branch=b_ccs, custodian_user=fabiola,
                leg_decisions={
                    legs_m1[0].id: {'received': True, 'condition': 'good'},
                    legs_m1[1].id: {'received': True, 'condition': 'good'},
                },
            )
            m1.refresh_from_db()
            self.assertEqual(m1.status, 'completed')
            self.assertTrue(m1.is_driver_fulfilled)
            self.assertEqual(res['received_ok_count'], 2)

            # 6. Fabiola organizes MAN-2 for Ramón (Caracas -> Valencia) -> Ramón verifies & starts trip
            s1.refresh_from_db()
            s2.refresh_from_db()
            m2 = create_dispatch_manifest(
                from_branch=b_ccs, to_branch=b_vln, driver=ramon, shipments=[s1, s2], actor=fabiola,
            )
            self.assertEqual(m2.status, 'pending_driver_check')
            driver_confirm_manifest_departure(
                manifest=m2, driver_user=ramon, checked_leg_ids=[l.id for l in m2.legs.all()],
            )
            m2.refresh_from_db()
            self.assertEqual(m2.status, 'in_transit')

        # 7. UI smoke check for Driver & Warehouse portals
        drv_client = Client()
        drv_client.force_login(diana)
        self.assertEqual(drv_client.get(reverse('logistics:driver_dashboard')).status_code, 200)
        wh_client = Client()
        wh_client.force_login(fabiola)
        self.assertEqual(wh_client.get(reverse('logistics:warehouse_portal') + '?tab=manifests').status_code, 200)

    def test_strict_fsm_7_stage_relay_and_piece_scan_locks(self):
        """
        Verify the 7-stage FSM 'posta olímpica' with Golden Rule locks:
        - Step 0: initialize_shipment_legs pre-creates planned legs (Caracas -> Maracay -> Ocumare)
        - Direct status mutation via api_update_shipment_status is blocked (403)
        - Cross-branch piece scan is blocked (403)
        - Step 2 & 3: Manifest + driver departure
        - Step 4: Scanning 1/2 pieces at relay does NOT close manifest; 2/2 closes it & sets at_relay_branch
        - Step 5 & 6: Leg 2 dispatch -> departure -> 2/2 scan at destination -> at_destination_branch + notified
        - Step 7: COD lock blocks delivery until invoice paid; final delivery closes custody & pieces
        """
        from logistics.models import ShipmentPiece
        from logistics.services.custody import (
            create_dispatch_manifest,
            driver_confirm_manifest_departure,
            initialize_shipment_legs,
        )
        from logistics.services.invoicing import create_invoice_for_shipment, mark_invoice_paid

        with tenant_context(self.org_a):
            b_ccs = Branch.objects.create(
                tenant=self.org_a, name='Principal CCS FSM', code='FSM-CCS',
                branch_level='principal', is_collection_center=True, is_hub=True,
                city='Caracas', state='Distrito Capital', address='Av. Miranda',
                location=Point(-66.8535, 10.4910, srid=4326),
            )
            b_mcy = Branch.objects.create(
                tenant=self.org_a, name='Acopio MCY FSM', code='FSM-MCY',
                branch_level='primary', is_collection_center=True, parent_hub=b_ccs,
                city='Maracay', state='Aragua', address='Av. Bolívar',
                location=Point(-67.5958, 10.2469, srid=4326),
            )
            b_ocu = Branch.objects.create(
                tenant=self.org_a, name='Sucursal OCU FSM', code='FSM-OCU',
                branch_level='secondary', is_collection_center=False, parent_hub=b_mcy,
                city='Ocumare', state='Aragua', address='Calle Bolívar',
                location=Point(-67.7717, 10.4578, srid=4326),
            )
            wh_ccs = User.objects.create_user(username='wh_fsm_ccs', password='Password123!', tenant=self.org_a, role='warehouse', branch=b_ccs)
            wh_mcy = User.objects.create_user(username='wh_fsm_mcy', password='Password123!', tenant=self.org_a, role='warehouse', branch=b_mcy)
            wh_ocu = User.objects.create_user(username='wh_fsm_ocu', password='Password123!', tenant=self.org_a, role='warehouse', branch=b_ocu)
            disp_ocu = User.objects.create_user(username='disp_fsm_ocu', password='Password123!', tenant=self.org_a, role='dispatcher', branch=b_ocu)
            drv_1 = User.objects.create_user(username='drv_fsm_1', password='Password123!', tenant=self.org_a, role='driver', branch=b_ccs)
            drv_2 = User.objects.create_user(username='drv_fsm_2', password='Password123!', tenant=self.org_a, role='driver', branch=b_mcy)

            q = quote_shipment(
                tenant=self.org_a, origin_lat=10.4910, origin_lng=-66.8535,
                dest_lat=10.4578, dest_lng=-67.7717, weight_kg=Decimal('3.25'),
                payment_modality='cod', delivery_modality='pickup_office',
                origin_branch=b_ccs, dest_branch=b_ocu,
            )
            ship = Shipment.objects.create(
                tenant=self.org_a, status='created', payment_modality='cod', delivery_modality='pickup_office',
                sender_name='Ana', sender_phone='0414-111', recipient_name='Luis', recipient_phone='0414-222',
                recipient_document='V-35454353',
                origin_branch=b_ccs, origin_address=b_ccs.address, origin_location=b_ccs.location,
                destination_branch=b_ocu, destination_address=b_ocu.address, destination_location=b_ocu.location,
                current_branch=b_ccs, current_location=b_ccs.location,
                weight_kg=Decimal('3.25'), pieces_count=2, quoted_price=q['total_price'],
                distance_km=q['distance_km'], estimated_duration_min=q['duration_min'],
                route_geometry=q['linestring'],
            )
            p1 = ShipmentPiece.objects.create(tenant=self.org_a, shipment=ship, piece_number=1, weight_kg=Decimal('3.00'), current_branch=b_ccs)
            p2 = ShipmentPiece.objects.create(tenant=self.org_a, shipment=ship, piece_number=2, weight_kg=Decimal('0.25'), current_branch=b_ccs)
            inv = create_invoice_for_shipment(shipment=ship, quote=q, user=wh_ccs, payment_method='pago_movil')

            # Step 0: pre-planned legs (Caracas -> Maracay -> Ocumare)
            legs = initialize_shipment_legs(ship, actor=wh_ccs)
            self.assertEqual(len(legs), 2)
            self.assertEqual(legs[0].to_branch_id, b_mcy.id)
            self.assertEqual(legs[1].to_branch_id, b_ocu.id)
            self.assertEqual(legs[0].status, 'planned')

        # Direct status mutation must be rejected with 403
        c_mcy = Client()
        c_mcy.force_login(wh_mcy)
        r_mut = c_mcy.post(reverse('logistics:api_update_shipment_status', args=[ship.pk]), {'status': 'delivered'})
        self.assertEqual(r_mut.status_code, 403)

        # Cross-branch scan while still in Caracas must be rejected
        r_cross = c_mcy.post(reverse('logistics:api_scan_shipment_piece', args=[ship.pk]), {'piece_code': p1.piece_code, 'action': 'load'})
        self.assertEqual(r_cross.status_code, 403)

        # Step 2 & 3: Caracas warehouse MUST scan 100% of pieces (load) before creating manifest
        from django.core.exceptions import ValidationError as DjangoValidationError
        c_ccs = Client()
        c_ccs.force_login(wh_ccs)
        with tenant_context(self.org_a):
            with self.assertRaises(DjangoValidationError):
                create_dispatch_manifest(from_branch=b_ccs, to_branch=b_mcy, driver=drv_1, shipments=[ship], actor=wh_ccs)

        # Scan 1/2 -> still blocked
        self.assertEqual(c_ccs.post(reverse('logistics:api_scan_shipment_piece', args=[ship.pk]), {'piece_code': p1.piece_code, 'action': 'load'}).status_code, 200)
        with tenant_context(self.org_a):
            with self.assertRaises(DjangoValidationError):
                create_dispatch_manifest(from_branch=b_ccs, to_branch=b_mcy, driver=drv_1, shipments=[ship], actor=wh_ccs)

        # Scan 2/2 -> manifest allowed (reusing planned leg #1)
        self.assertEqual(c_ccs.post(reverse('logistics:api_scan_shipment_piece', args=[ship.pk]), {'piece_code': p2.piece_code, 'action': 'load'}).status_code, 200)
        with tenant_context(self.org_a):
            m1 = create_dispatch_manifest(from_branch=b_ccs, to_branch=b_mcy, driver=drv_1, shipments=[ship], actor=wh_ccs)
            self.assertEqual(ship.legs.count(), 2)  # Reused planned leg #1, no duplicate
            driver_confirm_manifest_departure(manifest=m1, driver_user=drv_1, checked_leg_ids=[l.id for l in m1.legs.all()])
            ship.refresh_from_db()
            self.assertEqual(ship.status, 'in_transit')
            self.assertIsNone(ship.current_branch_id)

        # Step 4: Maracay scans 1/2 pieces -> still in_transit, manifest still open
        r_p1 = c_mcy.post(reverse('logistics:api_scan_shipment_piece', args=[ship.pk]), {'piece_code': p1.piece_code, 'action': 'receive'})
        self.assertEqual(r_p1.status_code, 200)
        self.assertFalse(r_p1.json()['completed'])
        ship.refresh_from_db()
        self.assertEqual(ship.status, 'in_transit')

        # Scanning 2/2 closes manifest #1 and transitions shipment to at_relay_branch
        r_p2 = c_mcy.post(reverse('logistics:api_scan_shipment_piece', args=[ship.pk]), {'piece_code': p2.piece_code, 'action': 'receive'})
        self.assertEqual(r_p2.status_code, 200)
        self.assertTrue(r_p2.json()['completed'])
        ship.refresh_from_db()
        m1.refresh_from_db()
        self.assertEqual(ship.status, 'at_relay_branch')
        self.assertEqual(ship.current_branch_id, b_mcy.id)
        self.assertEqual(m1.status, 'completed')

        # Step 5 & 6: Maracay scans 2/2 pieces for load -> dispatches leg #2 -> driver departs -> Ocumare scans 2/2 pieces
        self.assertEqual(c_mcy.post(reverse('logistics:api_scan_shipment_piece', args=[ship.pk]), {'piece_code': p1.piece_code, 'action': 'load'}).status_code, 200)
        self.assertEqual(c_mcy.post(reverse('logistics:api_scan_shipment_piece', args=[ship.pk]), {'piece_code': p2.piece_code, 'action': 'load'}).status_code, 200)
        with tenant_context(self.org_a):
            m2 = create_dispatch_manifest(from_branch=b_mcy, to_branch=b_ocu, driver=drv_2, shipments=[ship], actor=wh_mcy)
            self.assertEqual(ship.legs.count(), 2)
            driver_confirm_manifest_departure(manifest=m2, driver_user=drv_2, checked_leg_ids=[l.id for l in m2.legs.all()])

        c_ocu_wh = Client()
        c_ocu_wh.force_login(wh_ocu)
        self.assertEqual(c_ocu_wh.post(reverse('logistics:api_scan_shipment_piece', args=[ship.pk]), {'piece_code': p1.piece_code, 'action': 'receive'}).status_code, 200)
        r_fin = c_ocu_wh.post(reverse('logistics:api_scan_shipment_piece', args=[ship.pk]), {'piece_code': p2.piece_code, 'action': 'receive'})
        self.assertTrue(r_fin.json()['completed'])
        ship.refresh_from_db()
        self.assertEqual(ship.status, 'at_destination_branch')
        self.assertIsNotNone(ship.recipient_notified_at)

        # Step 7: COD lock blocks delivery while invoice is draft
        c_ocu_disp = Client()
        c_ocu_disp.force_login(disp_ocu)
        c_ocu_disp.post(reverse('logistics:branch_deliver_shipment', args=[b_ocu.pk, ship.pk]), {
            'verify_tracking_code': ship.tracking_code,
            'verify_recipient_document': 'V-35454353',
            'received_by_name': 'Luis',
        })
        ship.refresh_from_db()
        self.assertEqual(ship.status, 'at_destination_branch')  # Blocked by COD!

        # Pay COD invoice -> still blocked until 100% pieces scanned at counter
        with tenant_context(self.org_a):
            mark_invoice_paid(inv, disp_ocu, note='Pagado en taquilla Ocumare')
        c_ocu_disp.post(reverse('logistics:branch_deliver_shipment', args=[b_ocu.pk, ship.pk]), {
            'verify_tracking_code': ship.tracking_code,
            'verify_recipient_document': 'V-35454353',
            'received_by_name': 'Luis',
        })
        ship.refresh_from_db()
        self.assertEqual(ship.status, 'at_destination_branch')  # Blocked until pieces scanned!

        # Scan both pieces at counter -> final delivery succeeds and closes custody
        self.assertEqual(c_ocu_disp.post(reverse('logistics:api_scan_shipment_piece', args=[ship.pk]), {'piece_code': p1.piece_code, 'action': 'deliver'}).status_code, 200)
        self.assertEqual(c_ocu_disp.post(reverse('logistics:api_scan_shipment_piece', args=[ship.pk]), {'piece_code': p2.piece_code, 'action': 'deliver'}).status_code, 200)
        c_ocu_disp.post(reverse('logistics:branch_deliver_shipment', args=[b_ocu.pk, ship.pk]), {
            'verify_tracking_code': ship.tracking_code,
            'verify_recipient_document': 'V-35454353',
            'received_by_name': 'Luis',
        })
        ship.refresh_from_db()
        self.assertEqual(ship.status, 'delivered')
        self.assertIsNone(ship.current_branch_id)
        self.assertEqual(ship.delivered_by_id, disp_ocu.id)
        self.assertEqual(ship.pieces.filter(status='delivered').count(), 2)

    def test_corridor_multi_stop_route_groups_manifests_by_branch(self):
        """
        A corridor multi-stop route (to_branch='') groups selected shipments by their
        expected next hop/destination branch, creating 1 DeliveryRoute, 1 RouteStop per
        stop office, and 1 DispatchManifest per unique target branch.
        """
        from logistics.models import DispatchManifest, Functionality, FunctionalityGroup, ShipmentPiece

        grp, _ = FunctionalityGroup.objects.get_or_create(name='Rutas', defaults={'order': 1})
        func_opt, _ = Functionality.objects.get_or_create(
            codename='optimize_routes',
            defaults={'group': grp, 'name': 'Optimizar Rutas'},
        )
        self.admin_a.functionalities.add(func_opt)

        with tenant_context(self.org_a):
            branch_mcy = Branch.objects.create(
                tenant=self.org_a, name='Maracay Acopio', code='MCY', city='Maracay',
                address='Maracay', location=Point(-67.5911, 10.2469, srid=4326),
                branch_level='primary', is_collection_center=True,
            )
            branch_vdc = Branch.objects.create(
                tenant=self.org_a, name='Sucursal Villa de Cura', code='VDC', city='Villa de Cura',
                address='Villa de Cura', location=Point(-67.4894, 10.0386, srid=4326),
            )
            self.admin_a.branch = branch_mcy
            self.admin_a.save(update_fields=['branch'])
            self.driver_a.branch = branch_mcy
            self.driver_a.save(update_fields=['branch'])
            self.vehicle_a.home_branch = branch_mcy
            self.vehicle_a.save(update_fields=['home_branch'])

            ship_vdc = Shipment.objects.create(
                tenant=self.org_a, tracking_code='ALP-CORR-001',
                sender_name='Rem 1', sender_phone='04120000001',
                recipient_name='Dest VDC', recipient_phone='04120000002',
                origin_branch=branch_mcy, origin_address='Maracay',
                origin_location=branch_mcy.location,
                destination_branch=branch_vdc, current_branch=branch_mcy,
                destination_address='Villa de Cura',
                destination_location=branch_vdc.location,
                description='Caja VDC', weight_kg=Decimal('2.00'),
                distance_km=Decimal('32.00'), quoted_price=Decimal('10.00'),
                status='created',
            )
            piece_vdc = ShipmentPiece.objects.create(
                tenant=self.org_a, shipment=ship_vdc, piece_number=1,
                piece_code='ALP-CORR-001-P1', weight_kg=Decimal('2.00'),
                description='Caja VDC', current_branch=branch_mcy, status='registered',
            )

            ship_ccs = Shipment.objects.create(
                tenant=self.org_a, tracking_code='ALP-CORR-002',
                sender_name='Rem 2', sender_phone='04120000003',
                recipient_name='Dest CCS', recipient_phone='04120000004',
                origin_branch=branch_mcy, origin_address='Maracay',
                origin_location=branch_mcy.location,
                destination_branch=self.branch_a1, current_branch=branch_mcy,
                destination_address='Caracas',
                destination_location=self.branch_a1.location,
                description='Caja CCS', weight_kg=Decimal('3.00'),
                distance_km=Decimal('100.00'), quoted_price=Decimal('15.00'),
                status='created',
            )
            piece_ccs = ShipmentPiece.objects.create(
                tenant=self.org_a, shipment=ship_ccs, piece_number=1,
                piece_code='ALP-CORR-002-P1', weight_kg=Decimal('3.00'),
                description='Caja CCS', current_branch=branch_mcy, status='registered',
            )

        client = Client()
        client.force_login(self.admin_a)
        resp = client.post(reverse('logistics:route_create'), {
            'name': 'Corredor Centro-VDC-CCS',
            'route_date': '2026-12-15',
            'origin_branch': str(branch_mcy.id),
            'to_branch': '',
            'driver': str(self.driver_a.id),
            'vehicle': str(self.vehicle_a.id),
            'enforce_piece_scan': '1',
            'auto_optimize': '0',
            'shipment_ids': [str(ship_vdc.id), str(ship_ccs.id)],
            'piece_ids': [str(piece_vdc.id), str(piece_ccs.id)],
        }, follow=True)
        msgs = [str(m) for m in resp.context['messages']] if resp.context and 'messages' in resp.context else []

        self.assertEqual(resp.status_code, 200)
        with tenant_context(self.org_a):
            self.assertEqual(DeliveryRoute.objects.count(), 1, f"Redirect={resp.redirect_chain} Msgs={msgs}")
            route = DeliveryRoute.objects.first()
            self.assertEqual(RouteStop.objects.filter(route=route).count(), 2)
            manifests = DispatchManifest.objects.filter(from_branch=branch_mcy)
            self.assertEqual(manifests.count(), 2)
            target_ids = set(manifests.values_list('to_branch_id', flat=True))
            self.assertEqual(target_ids, {branch_vdc.id, self.branch_a1.id})
            piece_vdc.refresh_from_db()
            piece_ccs.refresh_from_db()
            self.assertEqual(piece_vdc.status, 'loaded')
            self.assertEqual(piece_ccs.status, 'loaded')

    def test_counter_pickup_with_piece_ids_and_identity_validation(self):
        """
        Counter pickup at destination branch validates:
        - Role (dispatcher/company_admin, never warehouse)
        - 100% active piece_ids confirmed
        - Exact tracking_code and normalized recipient_document
        - Marks shipment and all active pieces as delivered.
        """
        from logistics.models import Functionality, FunctionalityGroup, ShipmentPiece

        grp, _ = FunctionalityGroup.objects.get_or_create(name='Sucursales', defaults={'order': 1})
        func_op, _ = Functionality.objects.get_or_create(
            codename='operate_branch',
            defaults={'group': grp, 'name': 'Operar Sucursal'},
        )
        with tenant_context(self.org_a):
            disp_ccs = User.objects.create_user(
                username='disp_ccs_pickup', password='Password123!',
                tenant=self.org_a, role='dispatcher', branch=self.branch_a1,
            )
            disp_ccs.functionalities.add(func_op)
            wh_ccs = User.objects.create_user(
                username='wh_ccs_pickup', password='Password123!',
                tenant=self.org_a, role='warehouse', branch=self.branch_a1,
            )
            func_wh, _ = Functionality.objects.get_or_create(
                codename='operate_warehouse',
                defaults={'group': grp, 'name': 'Operar Depósito'},
            )
            wh_ccs.functionalities.add(func_wh)

            ship = Shipment.objects.create(
                tenant=self.org_a, tracking_code='ALP-PICK-001',
                sender_name='Juana', sender_phone='04121111111',
                recipient_name='Ricardo Pacheco', recipient_phone='02413242342',
                recipient_document='V-32111111',
                origin_branch=self.branch_a2, origin_address='Catia',
                origin_location=self.branch_a2.location,
                destination_branch=self.branch_a1, current_branch=self.branch_a1,
                destination_address='Chacao', destination_location=self.branch_a1.location,
                description='Cargador y Documentos', weight_kg=Decimal('1.25'),
                distance_km=Decimal('10.00'), quoted_price=Decimal('8.36'),
                status='at_destination_branch',
            )
            p1 = ShipmentPiece.objects.create(
                tenant=self.org_a, shipment=ship, piece_number=1,
                piece_code='ALP-PICK-001-P1', weight_kg=Decimal('1.00'),
                current_branch=self.branch_a1, status='at_destination',
            )
            p2 = ShipmentPiece.objects.create(
                tenant=self.org_a, shipment=ship, piece_number=2,
                piece_code='ALP-PICK-001-P2', weight_kg=Decimal('0.25'),
                current_branch=self.branch_a1, status='at_destination',
            )

        url = reverse('logistics:branch_deliver_shipment', args=[self.branch_a1.pk, ship.pk])

        # 1. Warehouse role cannot deliver at counter
        c_wh = Client()
        c_wh.force_login(wh_ccs)
        c_wh.post(url, {
            'verify_tracking_code': 'ALP-PICK-001',
            'verify_recipient_document': 'V32111111',
            'received_by_name': 'Ricardo Pacheco',
            'piece_ids': [str(p1.id), str(p2.id)],
        })
        ship.refresh_from_db()
        self.assertEqual(ship.status, 'at_destination_branch')

        # 2. Dispatcher missing piece p2 is blocked
        c_disp = Client()
        c_disp.force_login(disp_ccs)
        c_disp.post(url, {
            'verify_tracking_code': 'ALP-PICK-001',
            'verify_recipient_document': 'V32111111',
            'received_by_name': 'Ricardo Pacheco',
            'piece_ids': [str(p1.id)],
        })
        ship.refresh_from_db()
        self.assertEqual(ship.status, 'at_destination_branch')

        # 3. Dispatcher with wrong document is blocked
        c_disp.post(url, {
            'verify_tracking_code': 'ALP-PICK-001',
            'verify_recipient_document': 'V-99999999',
            'received_by_name': 'Ricardo Pacheco',
            'piece_ids': [str(p1.id), str(p2.id)],
        })
        ship.refresh_from_db()
        self.assertEqual(ship.status, 'at_destination_branch')

        # 4. Dispatcher with all piece_ids + valid code + valid document succeeds
        c_disp.post(url, {
            'verify_tracking_code': 'alp-pick-001',
            'verify_recipient_document': 'v32111111',
            'received_by_name': 'Ricardo Pacheco',
            'piece_ids': [str(p1.id), str(p2.id)],
        })
        ship.refresh_from_db()
        self.assertEqual(ship.status, 'delivered')
        self.assertIsNone(ship.current_branch_id)
        self.assertEqual(ship.delivered_by_id, disp_ccs.id)
        self.assertEqual(ship.pieces.filter(status='delivered').count(), 2)

    def test_counter_pickup_third_party_requires_auth_doc_and_photo(self):
        """
        Third-party pickup at counter requires authorized_person_document, received_by_name,
        and authorization_photo (authorization + titular ID photocopy).
        """
        from io import BytesIO
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile
        from logistics.models import Functionality, FunctionalityGroup, ShipmentPiece

        grp, _ = FunctionalityGroup.objects.get_or_create(name='Sucursales', defaults={'order': 1})
        func_op, _ = Functionality.objects.get_or_create(
            codename='operate_branch',
            defaults={'group': grp, 'name': 'Operar Sucursal'},
        )
        with tenant_context(self.org_a):
            disp_ccs = User.objects.create_user(
                username='disp_ccs_3p', password='Password123!',
                tenant=self.org_a, role='dispatcher', branch=self.branch_a1,
            )
            disp_ccs.functionalities.add(func_op)
            ship = Shipment.objects.create(
                tenant=self.org_a, tracking_code='ALP-3P-001',
                sender_name='Juana', sender_phone='04121111111',
                recipient_name='Ricardo Pacheco', recipient_phone='02413242342',
                recipient_document='V-32111111',
                origin_branch=self.branch_a2, origin_address='Catia',
                origin_location=self.branch_a2.location,
                destination_branch=self.branch_a1, current_branch=self.branch_a1,
                destination_address='Chacao', destination_location=self.branch_a1.location,
                description='Sobre', weight_kg=Decimal('0.50'),
                distance_km=Decimal('10.00'), quoted_price=Decimal('5.00'),
                status='at_destination_branch',
            )
            p1 = ShipmentPiece.objects.create(
                tenant=self.org_a, shipment=ship, piece_number=1,
                piece_code='ALP-3P-001-P1', weight_kg=Decimal('0.50'),
                current_branch=self.branch_a1, status='at_destination',
            )

        url = reverse('logistics:branch_deliver_shipment', args=[self.branch_a1.pk, ship.pk])
        c_disp = Client()
        c_disp.force_login(disp_ccs)

        # Missing photo -> blocked
        c_disp.post(url, {
            'verify_tracking_code': 'ALP-3P-001',
            'verify_recipient_document': 'V-32111111',
            'third_party_pickup': '1',
            'received_by_name': 'María Pérez',
            'authorized_person_document': 'V-19888777',
            'piece_ids': [str(p1.id)],
        })
        ship.refresh_from_db()
        self.assertEqual(ship.status, 'at_destination_branch')

        # Valid image photo + doc + piece_ids -> delivered
        buf = BytesIO()
        Image.new('RGB', (10, 10), color='white').save(buf, format='JPEG')
        photo = SimpleUploadedFile('auth_id.jpg', buf.getvalue(), content_type='image/jpeg')
        c_disp.post(url, {
            'verify_tracking_code': 'ALP-3P-001',
            'verify_recipient_document': 'V-32111111',
            'third_party_pickup': '1',
            'received_by_name': 'María Pérez',
            'authorized_person_document': 'V-19888777',
            'authorization_photo': photo,
            'piece_ids': [str(p1.id)],
        })
        ship.refresh_from_db()
        self.assertEqual(ship.status, 'delivered')
        self.assertTrue(ship.third_party_pickup)
        self.assertEqual(ship.received_by_name, 'María Pérez')
        self.assertEqual(ship.authorized_person_document, 'V-19888777')
        self.assertTrue(bool(ship.authorization_photo))

    def test_prepaid_invoice_locked_after_shipment_assigned_to_route(self):
        """
        A prepaid/paid invoice can be edited/annulled while the shipment is in 'created',
        but once the shipment is assigned to a route (status != 'created'), both editing
        and cancellation are blocked on the model, service, and views.
        """
        from logistics.services.invoicing import cancel_invoice_with_audit, update_invoice_with_audit

        with tenant_context(self.org_a):
            ship = Shipment.objects.create(
                tenant=self.org_a, tracking_code='ALP-INV-LOCK-001',
                sender_name='Remitente', sender_phone='04121111111',
                recipient_name='Destinatario', recipient_phone='04122222222',
                origin_branch=self.branch_a1, origin_address='Chacao',
                origin_location=self.branch_a1.location,
                destination_branch=self.branch_a2, current_branch=self.branch_a1,
                destination_address='Catia', destination_location=self.branch_a2.location,
                description='Paquete', weight_kg=Decimal('1.00'),
                distance_km=Decimal('10.00'), quoted_price=Decimal('10.00'),
                payment_modality='prepaid', status='created',
            )
            inv = Invoice.objects.create(
                tenant=self.org_a, shipment=ship, branch=self.branch_a1,
                invoice_number='FAC-LOCK-001', control_number='00-999001',
                client_name='Remitente', client_document='V-11111111',
                total_usd=Decimal('10.00'), total_bs=Decimal('1000.00'),
                state='paid',
            )
            self.assertTrue(inv.can_edit)
            self.assertTrue(inv.can_cancel)

            ship.status = 'assigned'
            ship.save(update_fields=['status'])
            inv.refresh_from_db()

            self.assertTrue(inv.is_locked_by_route)
            self.assertFalse(inv.can_edit)
            self.assertFalse(inv.can_cancel)

            with self.assertRaises(ValueError):
                update_invoice_with_audit(inv, {'client_name': 'Otro'}, self.admin_a, 'Corrección')
            with self.assertRaises(ValueError):
                cancel_invoice_with_audit(inv, self.admin_a, 'Anular')









