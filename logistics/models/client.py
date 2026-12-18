from django.db import models
from .base import TenantScopedModel


class Client(TenantScopedModel):
    """Customer / Shipper / Recipient directory scoped per tenant."""

    CLIENT_TYPE_CHOICES = [
        ('natural', 'Natural'),
        ('juridico', 'Jurídico'),
        ('firma', 'Firma Personal'),
    ]

    DOC_PREFIX_CHOICES = [
        ('V', 'V'),
        ('E', 'E'),
        ('J', 'J'),
        ('G', 'G'),
        ('P', 'P'),
    ]

    client_type = models.CharField(
        max_length=15,
        choices=CLIENT_TYPE_CHOICES,
        default='natural',
        verbose_name="Tipo de Cliente",
    )
    document = models.CharField(
        max_length=40,
        db_index=True,
        verbose_name="C.I. / RIF",
    )
    name = models.CharField(
        max_length=180,
        verbose_name="Nombre / Razón Social",
    )
    email = models.EmailField(
        blank=True,
        default='',
        verbose_name="Correo Electrónico",
    )
    phone = models.CharField(
        max_length=35,
        blank=True,
        default='',
        verbose_name="Teléfono Móvil",
    )
    phone_secondary = models.CharField(
        max_length=35,
        blank=True,
        default='',
        verbose_name="Teléfono Fijo",
    )
    address = models.TextField(
        blank=True,
        default='',
        verbose_name="Dirección / Domicilio Fiscal",
    )
    branch = models.ForeignKey(
        'logistics.Branch',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='clients',
        verbose_name="Sucursal de Registro",
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name="Activo",
    )
    notes = models.TextField(
        blank=True,
        default='',
        verbose_name="Observaciones",
    )

    class Meta(TenantScopedModel.Meta):
        verbose_name = "Cliente"
        verbose_name_plural = "Clientes"
        ordering = ['name', '-id']
        constraints = [
            models.UniqueConstraint(
                fields=['tenant', 'document'],
                name='uniq_client_tenant_document',
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.document})"

    @staticmethod
    def infer_client_type(document_str: str) -> str:
        doc = (document_str or '').strip().upper()
        if doc.startswith('J') or doc.startswith('G'):
            return 'juridico'
        return 'natural'

    @classmethod
    def upsert_from_party(cls, tenant, document: str, name: str, phone: str = '', email: str = '', address: str = '', branch=None, user=None):
        doc = (document or '').strip().upper()
        clean_name = (name or '').strip()
        if not tenant or not doc or not clean_name:
            return None
        obj, created = cls.all_objects.get_or_create(
            tenant=tenant,
            document=doc,
            defaults={
                'client_type': cls.infer_client_type(doc),
                'name': clean_name,
                'phone': (phone or '').strip(),
                'email': (email or '').strip(),
                'address': (address or '').strip(),
                'branch': branch,
                'create_by': user,
                'write_by': user,
            },
        )
        if not created:
            updates = []
            if clean_name and not obj.name:
                obj.name = clean_name
                updates.append('name')
            if phone and not obj.phone:
                obj.phone = phone.strip()
                updates.append('phone')
            if email and not obj.email:
                obj.email = email.strip()
                updates.append('email')
            if address and not obj.address:
                obj.address = address.strip()
                updates.append('address')
            if updates:
                obj.save(update_fields=updates)
        return obj
