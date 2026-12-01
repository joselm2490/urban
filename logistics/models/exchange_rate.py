from decimal import Decimal, ROUND_HALF_UP
from django.db import models
from django.utils import timezone


class ExchangeRate(models.Model):
    """Official daily USD -> VES (Bs.) exchange rate synced from BCV / DolarAPI."""

    currency_code = models.CharField(max_length=10, default='USD', db_index=True, verbose_name="Moneda")
    rate_date = models.DateField(default=timezone.localdate, db_index=True, verbose_name="Fecha de Tasa")
    rate = models.DecimalField(
        max_digits=20,
        decimal_places=6,
        verbose_name="Tasa (Bs. por 1 USD)",
    )
    source = models.CharField(
        max_length=100,
        default='BCV Oficial (DolarAPI)',
        verbose_name="Fuente",
    )
    active = models.BooleanField(default=True, verbose_name="Activa")
    create_date = models.DateTimeField(auto_now_add=True, verbose_name="Registrada el")
    write_date = models.DateTimeField(auto_now=True, verbose_name="Actualizada el")

    class Meta:
        verbose_name = "Tasa de Cambio (USD/Bs.)"
        verbose_name_plural = "Tasas de Cambio (USD/Bs.)"
        ordering = ['-rate_date', '-id']
        constraints = [
            models.UniqueConstraint(fields=['currency_code', 'rate_date'], name='unique_exchange_rate_currency_date')
        ]

    @property
    def rate_display(self) -> str:
        val = Decimal(str(self.rate or '0')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        return f"{val:,.2f}".replace(',', 'X').replace('.', ',').replace('X', '.')

    @property
    def rate_2dec(self) -> Decimal:
        return Decimal(str(self.rate or '0')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    def __str__(self):
        return f"{self.currency_code} — Bs. {self.rate_display} ({self.rate_date.strftime('%d/%m/%Y')})"
