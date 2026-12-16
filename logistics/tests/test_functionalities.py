import json
from decimal import Decimal
from logistics.utils.geo import GeoPoint as Point
from django.test import Client, TestCase
from django.urls import reverse

from logistics.models import (
    Branch,
    Functionality,
    FunctionalityGroup,
    Organization,
    SubscriptionPlan,
    User,
)
from logistics.services.permissions import ALL_FUNCTIONALITY_CODENAMES


class FunctionalitiesPermissionTests(TestCase):
    def setUp(self):
        self.plan = SubscriptionPlan.objects.create(
            code='pro_perm',
            name='Pro Perm',
            monthly_price=Decimal('99.00'),
        )
        self.org_a = Organization.objects.create(
            name='Urban Alpha C.A.',
            slug='urban-alpha',
            code_prefix='UAL',
            plan=self.plan,
            active=True,
        )
        self.org_b = Organization.objects.create(
            name='Urban Beta C.A.',
            slug='urban-beta',
            code_prefix='UBE',
            plan=self.plan,
            active=True,
        )
        self.branch_a1 = Branch.all_objects.create(
            tenant=self.org_a,
            name='Sucursal Caracas',
            code='CCS-1',
            city='Caracas',
            state='Distrito Capital',
            address='Av. Principal',
            location=Point(-66.9036, 10.4806, srid=4326),
            branch_level='principal',
            is_hub=True,
            active=True,
        )
        self.branch_a2 = Branch.all_objects.create(
            tenant=self.org_a,
            name='Sucursal Valencia',
            code='VLN-1',
            city='Valencia',
            state='Carabobo',
            address='Av. Bolívar',
            location=Point(-68.0077, 10.1620, srid=4326),
            branch_level='secondary',
            active=True,
        )
        self.branch_b1 = Branch.all_objects.create(
            tenant=self.org_b,
            name='Sucursal Maracaibo',
            code='MAR-1',
            city='Maracaibo',
            state='Zulia',
            address='Av. Bella Vista',
            location=Point(-71.6125, 10.6427, srid=4326),
            branch_level='principal',
            active=True,
        )

        self.superadmin = User.objects.create_user(
            username='sa_perm',
            password='Password123!',
            role='super_admin',
            is_superuser=True,
            is_staff=True,
        )
        self.company_admin = User.objects.create_user(
            username='admin_a1',
            password='Password123!',
            tenant=self.org_a,
            branch=self.branch_a1,
            role='company_admin',
        )
        self.dispatcher = User.objects.create_user(
            username='disp_a1',
            password='Password123!',
            tenant=self.org_a,
            branch=self.branch_a1,
            role='dispatcher',
        )
        self.other_branch_user = User.objects.create_user(
            username='disp_a2',
            password='Password123!',
            tenant=self.org_a,
            branch=self.branch_a2,
            role='dispatcher',
        )
        self.other_tenant_user = User.objects.create_user(
            username='disp_b1',
            password='Password123!',
            tenant=self.org_b,
            branch=self.branch_b1,
            role='dispatcher',
        )

    def test_catalog_seeded_and_new_users_receive_defaults(self):
        self.assertGreaterEqual(FunctionalityGroup.objects.count(), 7)
        existing_codes = set(Functionality.objects.values_list('codename', flat=True))
        self.assertTrue(set(ALL_FUNCTIONALITY_CODENAMES).issubset(existing_codes))
        self.assertTrue(self.dispatcher.functionalities.filter(codename='create_shipment').exists())
        self.assertFalse(self.dispatcher.functionalities.filter(codename='manage_vehicles').exists())
        self.assertTrue(self.company_admin.functionalities.filter(codename='manage_functionalities').exists())

    def test_permissions_override_roles_grant_and_revoke(self):
        client = Client()

        # 1. Dispatcher initially has create_shipment, NOT manage_vehicles
        client.force_login(self.dispatcher)
        self.assertEqual(client.get(reverse('logistics:shipment_create')).status_code, 200)
        self.assertEqual(client.get(reverse('logistics:vehicle_list')).status_code, 302)

        # 2. Revoke create_shipment & grant manage_vehicles directly on the dispatcher
        create_func = Functionality.objects.get(codename='create_shipment')
        veh_func = Functionality.objects.get(codename='manage_vehicles')
        self.dispatcher.functionalities.remove(create_func)
        self.dispatcher.functionalities.add(veh_func)

        self.assertEqual(client.get(reverse('logistics:shipment_create')).status_code, 302)
        resp_veh = client.get(reverse('logistics:vehicle_list'))
        self.assertEqual(resp_veh.status_code, 200)
        # Sidebar reflects granted permission and hides revoked permission
        self.assertContains(resp_veh, reverse('logistics:vehicle_list'))
        self.assertNotContains(resp_veh, reverse('logistics:shipment_create'))

        # 3. Revoking manage_vehicles from company_admin blocks /vehicles/ (no role bypass!)
        client.force_login(self.company_admin)
        self.assertEqual(client.get(reverse('logistics:vehicle_list')).status_code, 200)
        self.company_admin.functionalities.remove(veh_func)
        self.assertEqual(client.get(reverse('logistics:vehicle_list')).status_code, 302)

    def test_config_page_access_and_ajax_pagination(self):
        url = reverse('logistics:functionality_config_list')
        client = Client()

        # Dispatcher without manage_functionalities is denied
        client.force_login(self.dispatcher)
        self.assertEqual(client.get(url).status_code, 302)

        # Company admin with manage_functionalities can access and only sees their branch
        client.force_login(self.company_admin)
        resp = client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Configuración de Funcionalidades')

        ajax_resp = client.get(
            url,
            {'ajax': '1', 'category': 'todos', 'search': 'disp'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(ajax_resp.status_code, 200)
        payload = ajax_resp.json()
        self.assertTrue(payload['success'])
        usernames = [u['username'] for u in payload['users']]
        self.assertIn('disp_a1', usernames)
        self.assertNotIn('disp_a2', usernames)
        self.assertNotIn('disp_b1', usernames)

    def test_api_assign_functionalities_records_history_and_enforces_scope(self):
        client = Client()
        api_url_disp = reverse('logistics:api_user_functionalities', args=[self.dispatcher.pk])

        # Unauthorized dispatcher gets 403 JSON
        client.force_login(self.dispatcher)
        resp_denied = client.get(api_url_disp, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(resp_denied.status_code, 403)

        # Company admin updates dispatcher's permissions within same branch
        client.force_login(self.company_admin)
        resp_get = client.get(api_url_disp, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(resp_get.status_code, 200)
        self.assertTrue(resp_get.json()['success'])

        # Attempt to assign manage_vehicles + privilege-escalated manage_tariffs (which admin lacks)
        resp_post = client.post(
            api_url_disp,
            data=json.dumps({'functionalities': ['view_shipments', 'manage_vehicles', 'manage_tariffs']}),
            content_type='application/json',
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp_post.status_code, 200)
        self.assertTrue(resp_post.json()['success'])

        self.dispatcher.refresh_from_db()
        codes = set(self.dispatcher.functionalities.values_list('codename', flat=True))
        self.assertIn('view_shipments', codes)
        self.assertIn('manage_vehicles', codes)
        # Privilege escalation blocked
        self.assertNotIn('manage_tariffs', codes)
        # History recorded
        self.assertIn('admin_a1', self.dispatcher.functionalities_history)
        self.assertIn('Se agregaron:', self.dispatcher.functionalities_history)

        # Cross-branch & cross-tenant & superadmin targets are forbidden for company_admin
        for forbidden_user in (self.other_branch_user, self.other_tenant_user, self.superadmin):
            r = client.post(
                reverse('logistics:api_user_functionalities', args=[forbidden_user.pk]),
                data=json.dumps({'functionalities': ['view_shipments']}),
                content_type='application/json',
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            )
            self.assertEqual(r.status_code, 403)

        # Super Admin can assign manage_tariffs to dispatcher
        client.force_login(self.superadmin)
        resp_sa = client.post(
            api_url_disp,
            data=json.dumps({'functionalities': ['view_shipments', 'manage_tariffs']}),
            content_type='application/json',
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp_sa.status_code, 200)
        self.assertTrue(self.dispatcher.functionalities.filter(codename='manage_tariffs').exists())
