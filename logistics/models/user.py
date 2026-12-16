from django.contrib.auth.models import AbstractUser
from django.db import models
from .functionality import Functionality


class User(AbstractUser):
    ROLE_CHOICES = [
        ('super_admin', 'Super Admin SaaS'),
        ('company_admin', 'Admin de Empresa'),
        ('dispatcher', 'Operador / Despachador'),
        ('warehouse', 'Depositario / Depósito'),
        ('driver', 'Conductor / Repartidor'),
    ]

    tenant = models.ForeignKey(
        'logistics.Organization',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='users',
        verbose_name="Empresa (Tenant)",
    )
    role = models.CharField(
        max_length=30,
        choices=ROLE_CHOICES,
        default='dispatcher',
        verbose_name="Rol Operativo",
        db_index=True,
    )
    phone = models.CharField(max_length=50, blank=True, default='', verbose_name="Teléfono")
    worker_code = models.CharField(
        max_length=32,
        unique=True,
        null=True,
        blank=True,
        db_index=True,
        verbose_name="Código de Trabajador",
    )
    branch = models.ForeignKey(
        'logistics.Branch',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='staff',
        verbose_name="Sucursal Asignada",
    )
    functionalities = models.ManyToManyField(
        Functionality,
        blank=True,
        related_name='users',
        verbose_name="Funcionalidades",
    )
    functionalities_history = models.TextField(
        blank=True,
        null=True,
        verbose_name="Historial de Funcionalidades",
    )
    must_change_password = models.BooleanField(default=False, verbose_name="Debe cambiar contraseña")
    write_date = models.DateTimeField(auto_now=True, verbose_name="Última modificación")

    class Meta:
        verbose_name = "Usuario"
        verbose_name_plural = "Usuarios"
        ordering = ['username']

    @property
    def is_super_admin(self):
        return bool(self.is_superuser or self.role == 'super_admin')

    def has_functionality(self, codename, allow_superuser=True):
        from logistics.services.permissions import user_has_functionality
        return user_has_functionality(self, codename, allow_superuser=allow_superuser)

    @property
    def display_name(self):
        full = (self.get_full_name() or '').strip()
        return full or self.username

    @property
    def role_display(self):
        if self.is_superuser:
            return 'Super Admin SaaS'
        return self.get_role_display()

    @classmethod
    def generate_unique_worker_code(cls, tenant=None):
        prefix = (getattr(tenant, 'code_prefix', None) or 'URB').upper()
        base = f"{prefix}-TRB-"
        last_num = 0
        existing = cls.objects.filter(worker_code__startswith=base).values_list('worker_code', flat=True)
        for code in existing:
            tail = (code or '').replace(base, '', 1)
            if tail.isdigit():
                last_num = max(last_num, int(tail))
        seq = last_num + 1
        while True:
            candidate = f"{base}{seq:04d}"
            if not cls.objects.filter(worker_code=candidate).exists():
                return candidate
            seq += 1

    def save(self, *args, **kwargs):
        if not self.worker_code:
            self.worker_code = self.generate_unique_worker_code(self.tenant)
        super().save(*args, **kwargs)

    def __str__(self):
        tenant_lbl = f" [{self.tenant.code_prefix}]" if self.tenant_id else " [SaaS]"
        return f"{self.display_name}{tenant_lbl}"
