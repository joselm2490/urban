from decimal import Decimal
from logistics.utils.geo import GeoPoint as Point
from django.core.management.base import BaseCommand
from django.db import transaction
from logistics.models import Branch, Organization, User, Vehicle
from logistics.utils.name_utils import next_unique_full_name, taken_name_keys


# Complete Venezuelan Hub & Spoke Network (9 Regions, 36 Offices)
# All NEW offices are company-owned ('own' = NO afiliadas).
# Existing affiliates (URB-BQTO, URB-CLZ) preserve their 'franchise' branch_type if already set.
NATIONAL_NETWORK = [
    # ── 1. REGIÓN CAPITAL ──
    {
        'code': 'URB-CCS', 'name': 'Agencia Principal Caracas', 'region': 'capital',
        'branch_level': 'principal', 'is_collection_center': True, 'is_hub': True, 'parent_code': None,
        'state': 'Distrito Capital', 'city': 'Caracas',
        'address': 'Av. Francisco de Miranda, Torre Principal, Chacao, Caracas',
        'phone': '0212-265-4100', 'lat': 10.4910, 'lng': -66.8535,
    },
    {
        'code': 'URB-LTQ', 'name': 'Agencia Los Teques', 'region': 'capital',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-CCS',
        'state': 'Miranda', 'city': 'Los Teques',
        'address': 'Av. Bermúdez, C.C. La Hoyada, Los Teques, Miranda',
        'phone': '0212-322-4110', 'lat': 10.3445, 'lng': -67.0432,
    },
    {
        'code': 'URB-GUA', 'name': 'Agencia Guarenas / Guatire', 'region': 'capital',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-CCS',
        'state': 'Miranda', 'city': 'Guarenas',
        'address': 'Av. Intercomunal Guarenas-Guatire, C.C. Buenaventura, Miranda',
        'phone': '0212-363-5220', 'lat': 10.4703, 'lng': -66.6122,
    },
    {
        'code': 'URB-CHV', 'name': 'Agencia Charallave', 'region': 'capital',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-CCS',
        'state': 'Miranda', 'city': 'Charallave',
        'address': 'Av. Bolívar, C.C. Vanessa Mall, Charallave, Valles del Tuy',
        'phone': '0239-248-3100', 'lat': 10.2425, 'lng': -66.8572,
    },
    {
        'code': 'URB-LGR', 'name': 'Agencia Maiquetía / La Guaira', 'region': 'capital',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-CCS',
        'state': 'La Guaira', 'city': 'Maiquetía',
        'address': 'Av. Carlos Soublette, Zona Comercial Aeropuerto, Maiquetía, La Guaira',
        'phone': '0212-331-8400', 'lat': 10.5990, 'lng': -66.9565,
    },

    # ── 2. REGIÓN CENTRAL ──
    {
        'code': 'URB-VLN', 'name': 'Agencia Valencia', 'region': 'central',
        'branch_level': 'primary', 'is_collection_center': True, 'is_hub': False, 'parent_code': 'URB-CCS',
        'state': 'Carabobo', 'city': 'Valencia',
        'address': 'Zona Industrial Norte, Av. Henry Ford, Galpón Logístico 4, Valencia',
        'phone': '0241-832-7000', 'lat': 10.1579, 'lng': -67.9972,
    },
    {
        'code': 'URB-MCY', 'name': 'Agencia Maracay', 'region': 'central',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-VLN',
        'state': 'Aragua', 'city': 'Maracay',
        'address': 'Av. Bolívar Oeste, C.C. Parque Aragua, Maracay, Aragua',
        'phone': '0243-232-4500', 'lat': 10.2469, 'lng': -67.5958,
    },
    {
        'code': 'URB-SCA', 'name': 'Agencia San Carlos', 'region': 'central',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-VLN',
        'state': 'Cojedes', 'city': 'San Carlos',
        'address': 'Av. Bolívar, Edif. Centro Comercial San Carlos, Cojedes',
        'phone': '0258-433-2190', 'lat': 9.6612, 'lng': -68.5827,
    },

    # ── 3. REGIÓN CENTRO OCCIDENTAL ──
    {
        'code': 'URB-BQTO', 'name': 'Agencia Barquisimeto', 'region': 'centro_occidental',
        'branch_level': 'primary', 'is_collection_center': True, 'is_hub': False, 'parent_code': 'URB-CCS',
        'state': 'Lara', 'city': 'Barquisimeto',
        'address': 'Av. Lara, C.C. Churún Merú, Barquisimeto, Lara',
        'phone': '0251-254-3310', 'lat': 10.0678, 'lng': -69.3474,
    },
    {
        'code': 'URB-COR', 'name': 'Agencia Coro', 'region': 'centro_occidental',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-BQTO',
        'state': 'Falcón', 'city': 'Coro',
        'address': 'Av. Manaure, C.C. Costa Azul, Santa Ana de Coro, Falcón',
        'phone': '0268-251-6200', 'lat': 11.4045, 'lng': -69.6734,
    },
    {
        'code': 'URB-PFJ', 'name': 'Agencia Punto Fijo', 'region': 'centro_occidental',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-BQTO',
        'state': 'Falcón', 'city': 'Punto Fijo',
        'address': 'Av. Jacinto Lara, Zona Franca Paraguaná, Punto Fijo, Falcón',
        'phone': '0269-245-9100', 'lat': 11.6918, 'lng': -70.1996,
    },
    {
        'code': 'URB-ACA', 'name': 'Agencia Acarigua - Araure', 'region': 'centro_occidental',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-BQTO',
        'state': 'Portuguesa', 'city': 'Acarigua',
        'address': 'Av. Libertador, C.C. Llano Mall, Acarigua-Araure, Portuguesa',
        'phone': '0255-621-4400', 'lat': 9.5545, 'lng': -69.1956,
    },
    {
        'code': 'URB-GNR', 'name': 'Agencia Guanare', 'region': 'centro_occidental',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-BQTO',
        'state': 'Portuguesa', 'city': 'Guanare',
        'address': 'Carrera 5ta con Calle 15, Centro de Guanare, Portuguesa',
        'phone': '0257-251-3800', 'lat': 9.0418, 'lng': -69.7421,
    },
    {
        'code': 'URB-SFE', 'name': 'Agencia San Felipe', 'region': 'centro_occidental',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-BQTO',
        'state': 'Yaracuy', 'city': 'San Felipe',
        'address': 'Av. Libertador, Quinta Avenida, San Felipe, Yaracuy',
        'phone': '0254-231-5100', 'lat': 10.3399, 'lng': -68.7425,
    },

    # ── 4. REGIÓN ZULIANA ──
    {
        'code': 'URB-MCBO', 'name': 'Agencia Maracaibo', 'region': 'zuliana',
        'branch_level': 'primary', 'is_collection_center': True, 'is_hub': False, 'parent_code': 'URB-CCS',
        'state': 'Zulia', 'city': 'Maracaibo',
        'address': 'Av. 5 de Julio con Bella Vista, Centro Logístico Maracaibo, Zulia',
        'phone': '0261-797-8800', 'lat': 10.6545, 'lng': -71.6373,
    },
    {
        'code': 'URB-CAB', 'name': 'Agencia Cabimas / Ciudad Ojeda', 'region': 'zuliana',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-MCBO',
        'state': 'Zulia', 'city': 'Cabimas',
        'address': 'Av. Intercomunal, Sector Las Delicias, Costa Oriental del Lago, Zulia',
        'phone': '0264-241-6700', 'lat': 10.3991, 'lng': -71.4457,
    },

    # ── 5. REGIÓN LOS ANDES ──
    {
        'code': 'URB-SCR', 'name': 'Agencia San Cristóbal', 'region': 'los_andes',
        'branch_level': 'primary', 'is_collection_center': True, 'is_hub': False, 'parent_code': 'URB-CCS',
        'state': 'Táchira', 'city': 'San Cristóbal',
        'address': 'Av. Ferrero Tamayo, Centro Logístico Andino, San Cristóbal, Táchira',
        'phone': '0276-355-2400', 'lat': 7.7669, 'lng': -72.2250,
    },
    {
        'code': 'URB-VIG', 'name': 'Agencia El Vigía', 'region': 'los_andes',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-SCR',
        'state': 'Mérida', 'city': 'El Vigía',
        'address': 'Av. Bolívar con Troncal 001 (Panamericana), El Vigía, Mérida',
        'phone': '0275-881-4300', 'lat': 8.6136, 'lng': -71.6531,
    },
    {
        'code': 'URB-MRD', 'name': 'Agencia Mérida', 'region': 'los_andes',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-SCR',
        'state': 'Mérida', 'city': 'Mérida',
        'address': 'Av. Las Américas, C.C. Yuan Lin, Mérida',
        'phone': '0274-263-7100', 'lat': 8.5897, 'lng': -71.1561,
    },
    {
        'code': 'URB-VLR', 'name': 'Agencia Valera', 'region': 'los_andes',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-SCR',
        'state': 'Trujillo', 'city': 'Valera',
        'address': 'Av. Bolívar, C.C. Plaza, Valera, Trujillo',
        'phone': '0271-225-3900', 'lat': 9.3178, 'lng': -70.6036,
    },
    {
        'code': 'URB-BRN', 'name': 'Agencia Barinas', 'region': 'los_andes',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-SCR',
        'state': 'Barinas', 'city': 'Barinas',
        'address': 'Av. 23 de Enero, C.C. Cima, Barinas',
        'phone': '0273-532-6500', 'lat': 8.6226, 'lng': -70.2075,
    },

    # ── 6. REGIÓN LOS LLANOS ──
    {
        'code': 'URB-CLZ', 'name': 'Agencia Calabozo', 'region': 'los_llanos',
        'branch_level': 'primary', 'is_collection_center': True, 'is_hub': False, 'parent_code': 'URB-CCS',
        'state': 'Guárico', 'city': 'Calabozo',
        'address': 'Av. Octavio Viana, Centro de Calabozo, Guárico',
        'phone': '0246-871-4100', 'lat': 8.9242, 'lng': -67.4293,
    },
    {
        'code': 'URB-SJM', 'name': 'Agencia San Juan de los Morros', 'region': 'los_llanos',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-CLZ',
        'state': 'Guárico', 'city': 'San Juan de los Morros',
        'address': 'Av. Bolívar, C.C. Los Llanos, San Juan de los Morros, Guárico',
        'phone': '0246-431-5200', 'lat': 9.9115, 'lng': -67.3538,
    },
    {
        'code': 'URB-VLP', 'name': 'Agencia Valle de la Pascua', 'region': 'los_llanos',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-CLZ',
        'state': 'Guárico', 'city': 'Valle de la Pascua',
        'address': 'Av. Rómulo Gallegos, Centro Comercial Pascua, Guárico',
        'phone': '0235-341-7700', 'lat': 9.2155, 'lng': -66.0073,
    },
    {
        'code': 'URB-APU', 'name': 'Agencia Apure', 'region': 'los_llanos',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-CLZ',
        'state': 'Apure', 'city': 'San Fernando de Apure',
        'address': 'Av. Carabobo, Centro de San Fernando de Apure, Apure',
        'phone': '0247-341-2900', 'lat': 7.8878, 'lng': -67.4724,
    },

    # ── 7. REGIÓN NOR-ORIENTAL ──
    {
        'code': 'URB-BNA', 'name': 'Agencia Barcelona / PLC', 'region': 'nor_oriental',
        'branch_level': 'primary', 'is_collection_center': True, 'is_hub': False, 'parent_code': 'URB-CCS',
        'state': 'Anzoátegui', 'city': 'Barcelona',
        'address': 'Av. Intercomunal Jorge Rodríguez, Zona Industrial Los Montones, Barcelona',
        'phone': '0281-276-8200', 'lat': 10.1362, 'lng': -64.6862,
    },
    {
        'code': 'URB-TIG', 'name': 'Agencia El Tigre', 'region': 'nor_oriental',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-BNA',
        'state': 'Anzoátegui', 'city': 'El Tigre',
        'address': 'Av. Francisco de Miranda, C.C. San Remo Mall, El Tigre, Anzoátegui',
        'phone': '0283-235-4100', 'lat': 8.8875, 'lng': -64.2454,
    },
    {
        'code': 'URB-MAT', 'name': 'Agencia Maturín', 'region': 'nor_oriental',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-BNA',
        'state': 'Monagas', 'city': 'Maturín',
        'address': 'Av. Bolívar, C.C. Petroriente, Maturín, Monagas',
        'phone': '0291-642-5500', 'lat': 9.7457, 'lng': -63.1832,
    },
    {
        'code': 'URB-CUM', 'name': 'Agencia Cumaná', 'region': 'nor_oriental',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-BNA',
        'state': 'Sucre', 'city': 'Cumaná',
        'address': 'Av. Bermúdez, C.C. Marina Plaza, Cumaná, Sucre',
        'phone': '0293-431-6300', 'lat': 10.4539, 'lng': -64.1826,
    },
    {
        'code': 'URB-CAR', 'name': 'Agencia Carúpano', 'region': 'nor_oriental',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-BNA',
        'state': 'Sucre', 'city': 'Carúpano',
        'address': 'Av. Independencia, Edif. Comercial Paria, Carúpano, Sucre',
        'phone': '0294-331-2800', 'lat': 10.6678, 'lng': -63.2585,
    },

    # ── 8. REGIÓN GUAYANA ──
    {
        'code': 'URB-PZO', 'name': 'Agencia Puerto Ordaz', 'region': 'guayana',
        'branch_level': 'primary', 'is_collection_center': True, 'is_hub': False, 'parent_code': 'URB-CCS',
        'state': 'Bolívar', 'city': 'Ciudad Guayana',
        'address': 'Zona Industrial Unare II, Av. Paseo Caroní, Puerto Ordaz, Bolívar',
        'phone': '0286-952-4400', 'lat': 8.2971, 'lng': -62.7416,
    },
    {
        'code': 'URB-CBL', 'name': 'Agencia Ciudad Bolívar', 'region': 'guayana',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-PZO',
        'state': 'Bolívar', 'city': 'Ciudad Bolívar',
        'address': 'Av. Jesús Soto, C.C. Angostura, Ciudad Bolívar, Bolívar',
        'phone': '0285-632-7100', 'lat': 8.1292, 'lng': -63.5409,
    },
    {
        'code': 'URB-TUC', 'name': 'Agencia Tucupita', 'region': 'guayana',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-PZO',
        'state': 'Delta Amacuro', 'city': 'Tucupita',
        'address': 'Calle Pativilca con Av. Arismendi, Centro de Tucupita, Delta Amacuro',
        'phone': '0287-721-3400', 'lat': 9.0622, 'lng': -62.0500,
    },
    {
        'code': 'URB-PAY', 'name': 'Agencia Puerto Ayacucho', 'region': 'guayana',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-PZO',
        'state': 'Amazonas', 'city': 'Puerto Ayacucho',
        'address': 'Av. Orinoco, Zona Comercial Centro, Puerto Ayacucho, Amazonas',
        'phone': '0248-521-4800', 'lat': 5.6639, 'lng': -67.6236,
    },

    # ── 9. REGIÓN INSULAR ──
    {
        'code': 'URB-PMV', 'name': 'Agencia Porlamar', 'region': 'insular',
        'branch_level': 'primary', 'is_collection_center': True, 'is_hub': False, 'parent_code': 'URB-CCS',
        'state': 'Nueva Esparta', 'city': 'Porlamar',
        'address': 'Av. 4 de Mayo, Centro Logístico Margarita, Porlamar, Nueva Esparta',
        'phone': '0295-263-9100', 'lat': 10.9577, 'lng': -63.8697,
    },
    {
        'code': 'URB-ASU', 'name': 'Agencia La Asunción', 'region': 'insular',
        'branch_level': 'secondary', 'is_collection_center': False, 'is_hub': False, 'parent_code': 'URB-PMV',
        'state': 'Nueva Esparta', 'city': 'La Asunción',
        'address': 'Av. 31 de Julio, Sector Centro, La Asunción, Nueva Esparta',
        'phone': '0295-242-3600', 'lat': 11.0333, 'lng': -63.8628,
    },
]


FIRST_NAMES = [
    'Alejandro', 'Beatriz', 'Camilo', 'Daniela', 'Ernesto', 'Fabiola',
    'Gabriel', 'Helena', 'Ignacio', 'Jesús', 'Karla', 'Leonardo',
    'Mariana', 'Néstor', 'Oriana', 'Pablo', 'Raquel', 'Samuel',
]
LAST_NAMES = [
    'Acosta', 'Briceño', 'Castillo', 'Delgado', 'Escalona', 'Fuenmayor',
    'González', 'Herrera', 'Ibarra', 'Jiménez', 'Linares', 'Mendoza',
    'Navarro', 'Ochoa', 'Paredes', 'Quintero', 'Rojas', 'Salazar',
]


class Command(BaseCommand):
    help = "Seed/sync URBAN's 9-region Hub & Spoke national branch network (Principal, Primaria / Centro de Distribución, Secundaria) as non-affiliated own branches."

    @transaction.atomic
    def handle(self, *args, **options):
        org = (
            Organization.objects.filter(active=True, organization_type='urban_network').order_by('id').first()
            or Organization.objects.filter(active=True).order_by('id').first()
        )
        if not org:
            self.stderr.write("No active URBAN organization found.")
            return

        branch_map = {}
        created_count = 0
        updated_count = 0

        # Pass 1: create or update all 36 branches (without parent_hub yet)
        for item in NATIONAL_NETWORK:
            existing = Branch.all_objects.filter(tenant=org, code=item['code']).first()
            if existing:
                existing.name = item['name']
                existing.region = item['region']
                existing.branch_level = item['branch_level']
                existing.is_collection_center = item['is_collection_center']
                existing.is_hub = item['is_hub']
                existing.state = item['state']
                existing.city = item['city']
                existing.address = item['address']
                existing.phone = item['phone']
                existing.location = Point(item['lng'], item['lat'], srid=4326)
                existing.active = True
                # Preserve franchise status on existing affiliates (Barquisimeto & Calabozo)
                existing.save()
                branch_map[item['code']] = existing
                updated_count += 1
            else:
                b = Branch.all_objects.create(
                    tenant=org,
                    code=item['code'],
                    name=item['name'],
                    branch_type='own',  # Strictly NON-affiliated company branch
                    branch_level=item['branch_level'],
                    is_collection_center=item['is_collection_center'],
                    is_hub=item['is_hub'],
                    region=item['region'],
                    state=item['state'],
                    city=item['city'],
                    address=item['address'],
                    phone=item['phone'],
                    location=Point(item['lng'], item['lat'], srid=4326),
                    active=True,
                )
                branch_map[item['code']] = b
                created_count += 1

        # Pass 2: link parent_hub relationships
        for item in NATIONAL_NETWORK:
            b = branch_map[item['code']]
            parent = branch_map.get(item['parent_code']) if item['parent_code'] else None
            if b.parent_hub_id != (parent.id if parent else None):
                b.parent_hub = parent
                b.save(update_fields=['parent_hub', 'write_date'])

        # Pass 3: ensure every branch has 2 Gerentes, 2 Taquillas, 2 Repartidores & 2 Vehicles
        users_created = 0
        vehicles_created = 0
        taken_names = taken_name_keys(User)
        for idx, item in enumerate(NATIONAL_NETWORK):
            b = branch_map[item['code']]
            slug = item['code'].replace('URB-', '').lower()

            role_specs = [
                ('company_admin', 'gerente', 2),
                ('dispatcher', 'taquilla', 2),
                ('warehouse', 'deposito', 2),
                ('driver', 'chofer', 2),
            ]
            for r_i, (role_code, prefix, needed) in enumerate(role_specs):
                current_cnt = User.objects.filter(tenant=org, branch=b, role=role_code, is_active=True).count()
                for n in range(current_cnt + 1, needed + 1):
                    uname = f"{prefix}_{slug}{n}"
                    if User.objects.filter(username=uname).exists():
                        continue
                    fn, ln = next_unique_full_name(taken_names, seed=idx * 100 + r_i * 10 + n)
                    User.objects.create_user(
                        username=uname,
                        password='Demo1234!',
                        first_name=fn,
                        last_name=ln,
                        email=f"{uname}@urban.logistica",
                        phone=f"0414-{(300 + idx) % 900:03d}-{(1000 + r_i * 100 + n):04d}",
                        tenant=org,
                        role=role_code,
                        branch=b,
                        is_active=True,
                    )
                    users_created += 1

            # Vehicles (2 per branch: trunk truck + van for Hubs/Primarias; van + moto for Secundarias)
            v_cnt = Vehicle.all_objects.filter(tenant=org, home_branch=b, active=True).count()
            if v_cnt < 2:
                drivers = list(User.objects.filter(tenant=org, branch=b, role='driver', is_active=True).order_by('id'))
                veh_templates = (
                    [('truck', 'Iveco Eurocargo 7.5T', Decimal('7500.00')), ('van', 'Ford Transit Carga', Decimal('1500.00'))]
                    if b.branch_level in ('principal', 'primary')
                    else [('van', 'Toyota Hiace Panel', Decimal('1200.00')), ('motorcycle', 'Empire Keeway Cargo', Decimal('120.00'))]
                )
                for v_i in range(v_cnt, 2):
                    vtype, model_name, cap = veh_templates[v_i]
                    plate = f"U{slug[:2].upper()}{idx:02d}{v_i + 1}VE"
                    if Vehicle.all_objects.filter(tenant=org, plate=plate).exists():
                        continue
                    Vehicle.all_objects.create(
                        tenant=org,
                        plate=plate,
                        brand_model=model_name,
                        vehicle_type=vtype,
                        max_capacity_kg=cap,
                        home_branch=b,
                        assigned_driver=drivers[v_i] if v_i < len(drivers) else None,
                        status='available',
                        active=True,
                    )
                    vehicles_created += 1

        self.stdout.write(self.style.SUCCESS(
            f"Red Nacional URBAN sincronizada: {created_count} nuevas sucursales propias creadas, "
            f"{updated_count} actualizadas (Total: {len(NATIONAL_NETWORK)}). "
            f"Personal creado: {users_created}, Vehículos creados: {vehicles_created}."
        ))
