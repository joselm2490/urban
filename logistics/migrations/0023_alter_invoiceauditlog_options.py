from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('logistics', '0022_user_functionalities_history_and_seed'),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='invoiceauditlog',
            options={
                'base_manager_name': 'all_objects',
                'default_manager_name': 'objects',
                'ordering': ['create_date', 'id'],
                'verbose_name': 'Registro de Trazabilidad de Factura',
                'verbose_name_plural': 'Trazabilidad de Facturas',
            },
        ),
    ]
