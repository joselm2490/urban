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
    must_change_password = models.BooleanField(default=False, verbose_name="Debe cambiar contraseña")
    write_date = models.DateTimeField(auto_now=True, verbose_name="Última modificación")

    class Meta:
        verbose_name = "Usuario"
        verbose_name_plural = "Usuarios"
        ordering = ['username']

    @property
    def is_super_admin(self):
        return bool(self.is_superuser or self.role == 'super_admin')

    @property
    def display_name(self):
        full = (self.get_full_name() or '').strip()
        return full or self.username

    @property
    def role_display(self):
        if self.is_superuser:
            return 'Super Admin SaaS'
        return self.get_role_display()

    def __str__(self):
        tenant_lbl = f" [{self.tenant.code_prefix}]" if self.tenant_id else " [SaaS]"
        return f"{self.display_name}{tenant_lbl}"
