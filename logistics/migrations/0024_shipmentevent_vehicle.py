from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('logistics', '0023_alter_invoiceauditlog_options'),
    ]

    operations = [
        migrations.AddField(
            model_name='shipmentevent',
            name='vehicle',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='shipment_events',
                to='logistics.vehicle',
                verbose_name='Vehículo',
            ),
        ),
    ]
