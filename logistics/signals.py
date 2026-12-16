from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver
from logistics.middleware import get_current_user, get_current_tenant
from logistics.models.user import User
from logistics.services.permissions import assign_default_functionalities


@receiver(post_save, sender=User)
def assign_initial_user_functionalities(sender, instance, created, **kwargs):
    if not created or kwargs.get('raw', False):
        return
    try:
        assign_default_functionalities(instance, overwrite=False)
    except Exception:
        # Ignore during early migrations before Functionality table exists
        pass


@receiver(pre_save)
def populate_audit_and_tenant_fields(sender, instance, **kwargs):
    if getattr(sender, '_meta', None) is None or sender._meta.app_label != 'logistics':
        return
    if kwargs.get('raw', False):
        return

    update_fields = kwargs.get('update_fields')

    # Auto-bind tenant on creation if model is tenant-scoped and tenant is missing
    if instance._state.adding and hasattr(instance, 'tenant_id') and instance.tenant_id is None:
        tenant = get_current_tenant()
        if tenant and getattr(tenant, 'pk', None):
            if update_fields is None or 'tenant' in update_fields or 'tenant_id' in update_fields:
                instance.tenant_id = tenant.pk

    user = get_current_user()
    if not user or not getattr(user, 'pk', None):
        return

    if instance._state.adding and hasattr(instance, 'create_by_id'):
        if instance.create_by_id is None:
            if update_fields is None or 'create_by' in update_fields or 'create_by_id' in update_fields:
                instance.create_by_id = user.pk

    if hasattr(instance, 'write_by_id'):
        if update_fields is None or 'write_by' in update_fields or 'write_by_id' in update_fields:
            instance.write_by_id = user.pk
