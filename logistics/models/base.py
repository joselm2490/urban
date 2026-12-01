from django.conf import settings
from django.contrib.gis.db import models
from logistics.middleware import get_current_tenant


class TenantManager(models.Manager):
    """Automatically scopes queries to the active thread-local Organization (tenant)."""

    def get_queryset(self):
        qs = super().get_queryset()
        tenant = get_current_tenant()
        if tenant is not None:
            return qs.filter(tenant=tenant)
        return qs

    def for_tenant(self, tenant):
        return super().get_queryset().filter(tenant=tenant)


class AuditMixin(models.Model):
    create_date = models.DateTimeField(auto_now_add=True, verbose_name="Creado el")
    write_date = models.DateTimeField(auto_now=True, verbose_name="Última modificación el")
    create_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='%(class)s_created',
        verbose_name="Creado por",
    )
    write_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='%(class)s_modified',
        verbose_name="Última modificación por",
    )

    class Meta:
        abstract = True


class TenantScopedModel(AuditMixin):
    """Base model enforcing multi-tenant data isolation via tenant_id."""

    tenant = models.ForeignKey(
        'logistics.Organization',
        on_delete=models.CASCADE,
        related_name='%(class)ss',
        verbose_name="Empresa",
        db_index=True,
    )

    objects = TenantManager()
    all_objects = models.Manager()

    class Meta:
        abstract = True
        default_manager_name = 'objects'
        base_manager_name = 'all_objects'
