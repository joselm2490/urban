from django.db import migrations, models


def seed_functionalities_and_existing_users(apps, schema_editor):
    from logistics.services.permissions import (
        ROLE_DEFAULT_FUNCTIONALITIES,
        sync_functionality_catalog,
    )

    code_to_func = sync_functionality_catalog(apps_registry=apps)
    User = apps.get_model('logistics', 'User')

    for user in User.objects.all():
        role_key = 'super_admin' if user.is_superuser else (user.role or 'dispatcher')
        codenames = ROLE_DEFAULT_FUNCTIONALITIES.get(role_key, [])
        funcs = [code_to_func[c] for c in codenames if c in code_to_func]
        if funcs:
            user.functionalities.add(*funcs)


class Migration(migrations.Migration):

    dependencies = [
        ('logistics', '0021_alter_shipmentevent_options'),
    ]

    operations = [
        migrations.AddField(
            model_name='user',
            name='functionalities_history',
            field=models.TextField(blank=True, null=True, verbose_name='Historial de Funcionalidades'),
        ),
        migrations.RunPython(
            seed_functionalities_and_existing_users,
            migrations.RunPython.noop,
        ),
    ]
