import json
from decimal import Decimal
from logistics.utils.geo import GeoPoint as Point
from django.core.exceptions import PermissionDenied
from django.test import Client, TestCase
from django.urls import reverse
from logistics.middleware import tenant_context
from logistics.models import (
    Branch,
    ExchangeRate,
    Invoice,
    InvoiceAuditLog,
    InvoicePayment,
    Organization,
    Shipment,
    SubscriptionPlan,
    User,
)


class InvoiceProcesarPagoTests(TestCase):
    def setUp(self):
        self.plan = SubscriptionPlan.objects.create(
            name='Pro Pay', code='pro_pay', monthly_price=Decimal('50.00')
        )
        self.org = Organization.objects.create(
            name='Urban Pay Test',
            slug='urban-pay-test',
            code_prefix='UPT',
            email='pay@test.com',
            plan=self.plan,
        )
        self.admin = User.objects.create_user(
            username='pay_admin',
            password='Password123!',
            tenant=self.org,
            role='company_admin',
        )
        self.client = Client()
        self.client.force_login(self.admin)

        with tenant_context(self.org):
            self.branch = Branch.objects.create(
                tenant=self.org,
                name='Principal',
                code='P1',
                city='Caracas',
                address='Centro',
                location=Point(-66.9036, 10.4806, srid=4326),
                is_hub=True,
            )
            self.rate = ExchangeRate.objects.create(
                currency_code='USD',
                rate=Decimal('50.0000'),
                source='BCV Test',
            )
            self.shipment = Shipment.objects.create(
                tenant=self.org,
                origin_branch=self.branch,
                destination_branch=self.branch,
                sender_name='Remitente Test',
                sender_phone='04141234567',
                recipient_name='Destinatario Test',
                recipient_phone='04127654321',
                origin_address='Caracas',
                destination_address='Caracas',
                origin_location=Point(-66.9036, 10.4806, srid=4326),
                destination_location=Point(-66.9036, 10.4806, srid=4326),
                weight_kg=Decimal('2.00'),
                payment_modality='cod',
                exchange_rate=self.rate,
                exchange_rate_value=Decimal('50.0000'),
            )
            self.invoice = Invoice.objects.create(
                tenant=self.org,
                shipment=self.shipment,
                branch=self.branch,
                state='draft',
                client_name='Destinatario Test',
                client_document='V-12345678',
                payment_modality='cod',
                payment_method='pago_movil',
                exchange_rate=self.rate,
                exchange_rate_value=Decimal('50.0000'),
                subtotal_usd=Decimal('10.00'),
                subtotal_bs=Decimal('500.00'),
                iva_usd=Decimal('1.60'),
                iva_bs=Decimal('80.00'),
                postal_stamp_usd=Decimal('0.80'),
                postal_stamp_bs=Decimal('40.00'),
            )
            # Total: 12.40 USD / 620.00 Bs.

    def test_payment_info_endpoint_returns_expected_metadata(self):
        url = reverse('logistics:api_invoice_payment_info', args=[self.invoice.pk])
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['invoice_number'], self.invoice.invoice_number)
        self.assertEqual(data['total_bs'], '620.00')
        self.assertEqual(data['residual_bs'], '620.00')
        self.assertTrue(data['allow_partial_payments'])
        self.assertGreaterEqual(len(data['payment_methods']), 5)
        self.assertGreater(len(data['banks']), 0)

    def test_full_single_payment_marks_invoice_paid(self):
        url = reverse('logistics:api_process_invoice_payment', args=[self.invoice.pk])
        resp = self.client.post(
            url,
            data=json.dumps({
                'payments': [{
                    'payment_method': 'pago_movil',
                    'bank_name': 'Banesco',
                    'reference': '12345678',
                    'payment_date': '2026-12-07',
                    'amount_bs': '620.00',
                }],
                'note': 'Pago completo en taquilla',
            }),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data['success'])
        self.assertEqual(data['state'], 'paid')
        self.assertEqual(data['residual_bs'], '0.00')

        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.state, 'paid')
        self.assertIsNotNone(self.invoice.paid_at)
        self.assertEqual(self.invoice.payments.count(), 1)
        self.assertTrue(InvoiceAuditLog.all_objects.filter(invoice=self.invoice, action='paid').exists())

    def test_partial_payment_and_split_completion(self):
        url = reverse('logistics:api_process_invoice_payment', args=[self.invoice.pk])
        # 1) Abono parcial de Bs. 220.00
        resp1 = self.client.post(
            url,
            data=json.dumps({
                'payments': [{
                    'payment_method': 'bolivares_transfer',
                    'bank_name': 'Banco de Venezuela',
                    'reference': '99887766',
                    'payment_date': '2026-12-07',
                    'amount_bs': '220.00',
                }],
            }),
            content_type='application/json',
        )
        self.assertEqual(resp1.status_code, 200)
        d1 = resp1.json()
        self.assertEqual(d1['state'], 'draft')
        self.assertEqual(d1['paid_bs'], '220.00')
        self.assertEqual(d1['residual_bs'], '400.00')

        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.state, 'draft')
        self.assertTrue(InvoiceAuditLog.all_objects.filter(invoice=self.invoice, action='partial_payment').exists())

        # 2) Liquidar saldo restante de Bs. 400.00 con 2 métodos (Pago Móvil + Efectivo Bs.)
        resp2 = self.client.post(
            url,
            data=json.dumps({
                'payments': [
                    {
                        'payment_method': 'pago_movil',
                        'bank_name': 'Banco Mercantil',
                        'reference': '55443322',
                        'payment_date': '2026-12-07',
                        'amount_bs': '250.00',
                    },
                    {
                        'payment_method': 'bolivares_cash',
                        'bank_name': '',
                        'reference': 'EFEC001',
                        'payment_date': '2026-12-07',
                        'amount_bs': '150.00',
                    },
                ],
            }),
            content_type='application/json',
        )
        self.assertEqual(resp2.status_code, 200)
        d2 = resp2.json()
        self.assertEqual(d2['state'], 'paid')
        self.assertEqual(d2['paid_bs'], '620.00')
        self.assertEqual(d2['residual_bs'], '0.00')
        self.assertEqual(self.invoice.payments.count(), 3)

    def test_validations_duplicate_reference_and_overpayment(self):
        url = reverse('logistics:api_process_invoice_payment', args=[self.invoice.pk])
        check_url = reverse('logistics:api_check_payment_reference')

        # Missing bank for electronic method
        r_no_bank = self.client.post(
            url,
            data=json.dumps({
                'payments': [{
                    'payment_method': 'pago_movil',
                    'bank_name': '',
                    'reference': '123456',
                    'amount_bs': '100.00',
                }],
            }),
            content_type='application/json',
        )
        self.assertEqual(r_no_bank.status_code, 400)

        # Invalid short reference
        r_bad_ref = self.client.post(
            url,
            data=json.dumps({
                'payments': [{
                    'payment_method': 'pago_movil',
                    'bank_name': 'Banesco',
                    'reference': '123',
                    'amount_bs': '100.00',
                }],
            }),
            content_type='application/json',
        )
        self.assertEqual(r_bad_ref.status_code, 400)

        # Overpayment
        r_over = self.client.post(
            url,
            data=json.dumps({
                'payments': [{
                    'payment_method': 'bolivares_cash',
                    'reference': 'EFEC999',
                    'amount_bs': '700.00',
                }],
            }),
            content_type='application/json',
        )
        self.assertEqual(r_over.status_code, 400)

        # Cash requires alphanumeric reference (1-16 chars)
        r_empty_cash = self.client.post(
            url,
            data=json.dumps({
                'payments': [{
                    'payment_method': 'bolivares_cash',
                    'reference': '',
                    'amount_bs': '100.00',
                }],
            }),
            content_type='application/json',
        )
        self.assertEqual(r_empty_cash.status_code, 400)

        # Valid partial payment registers reference
        r_ok = self.client.post(
            url,
            data=json.dumps({
                'payments': [{
                    'payment_method': 'pago_movil',
                    'bank_name': 'Banesco',
                    'reference': '77889900',
                    'amount_bs': '100.00',
                }],
            }),
            content_type='application/json',
        )
        self.assertEqual(r_ok.status_code, 200)

        # Check reference endpoint detects it
        chk = self.client.get(f"{check_url}?reference=77889900")
        self.assertEqual(chk.status_code, 200)
        self.assertTrue(chk.json()['exists'])

        # Duplicate reference rejected
        r_dup = self.client.post(
            url,
            data=json.dumps({
                'payments': [{
                    'payment_method': 'pago_movil',
                    'bank_name': 'Banesco',
                    'reference': '77889900',
                    'amount_bs': '100.00',
                }],
            }),
            content_type='application/json',
        )
        self.assertEqual(r_dup.status_code, 400)

        # Immutable payment row cannot be deleted
        payment = self.invoice.payments.first()
        with self.assertRaises(PermissionDenied):
            payment.delete()

    def test_shipment_create_with_procesar_pago_modal_payload(self):
        url = reverse('logistics:shipment_create')
        resp_get = self.client.get(url)
        self.assertEqual(resp_get.status_code, 200)
        self.assertContains(resp_get, 'openSinglePaymentModalForQuote')

        with tenant_context(self.org):
            dest_branch = Branch.objects.create(
                tenant=self.org,
                name='Sucursal Destino',
                code='D1',
                city='Valencia',
                address='Centro Valencia',
                location=Point(-68.0077, 10.1620, srid=4326),
            )

        # Create a prepaid shipment with split payment lines from the modal
        from logistics.services.pricing import quote_shipment
        quote = quote_shipment(
            tenant=self.org,
            origin_lat=10.4806,
            origin_lng=-66.9036,
            dest_lat=10.1620,
            dest_lng=-68.0077,
            weight_kg=Decimal('2.00'),
            service_level='standard',
            payment_modality='prepaid',
            delivery_modality='pickup_office',
            origin_branch=self.branch,
            dest_branch=dest_branch,
            declared_value=Decimal('20.00'),
        )
        total_bs = quote['total_price_bs']
        half_bs = (total_bs / Decimal('2')).quantize(Decimal('0.01'))
        rest_bs = total_bs - half_bs

        resp_post = self.client.post(url, {
            'origin_branch': self.branch.pk,
            'destination_branch': dest_branch.pk,
            'sender_name': 'Carlos Perez',
            'sender_document': 'V-19888777',
            'sender_phone': '04141112233',
            'origin_address': 'Caracas',
            'recipient_name': 'Maria Gomez',
            'recipient_document': 'V-20111222',
            'recipient_phone': '04123334455',
            'destination_address': 'Valencia',
            'weight_kg': '2.00',
            'pieces_count': '1',
            'package_type': 'merchandise',
            'declared_value': '20.00',
            'payment_modality': 'prepaid',
            'payment_method': 'pago_movil',
            'payments_json': json.dumps([
                {
                    'payment_method': 'pago_movil',
                    'bank_name': 'Banesco',
                    'reference': '44556677',
                    'payment_date': '2026-12-07',
                    'amount_bs': str(half_bs),
                },
                {
                    'payment_method': 'bolivares_cash',
                    'bank_name': '',
                    'reference': 'CASH2026',
                    'payment_date': '2026-12-07',
                    'amount_bs': str(rest_bs),
                },
            ]),
            'payment_note': 'Pago mixto en taquilla origen',
        })
        self.assertEqual(resp_post.status_code, 302)
        new_inv = Invoice.all_objects.filter(client_name='Carlos Perez').first()
        self.assertIsNotNone(new_inv)
        self.assertEqual(new_inv.state, 'paid')
        self.assertEqual(new_inv.payments.count(), 2)
        self.assertEqual(new_inv.residual_bs, Decimal('0.00'))
