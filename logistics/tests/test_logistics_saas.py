import json
from decimal import Decimal
from unittest.mock import patch
from django.contrib.gis.geos import Point
from django.test import TestCase, Client
from django.urls import reverse
from logistics.middleware import tenant_context
from logistics.models import (
    Branch,
    DeliveryRoute,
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


