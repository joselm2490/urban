from django.db import models


class FunctionalityGroup(models.Model):
    name = models.CharField(max_length=100, verbose_name="Grupo")
    order = models.IntegerField(default=0, verbose_name="Orden")

    class Meta:
        verbose_name = "Grupo de Funcionalidad"
        verbose_name_plural = "Grupos de Funcionalidades"
        ordering = ['order', 'name']

    def __str__(self):
        return self.name


class Functionality(models.Model):
    group = models.ForeignKey(
        FunctionalityGroup,
        on_delete=models.CASCADE,
        related_name='functionalities',
        verbose_name="Grupo",
    )
    name = models.CharField(max_length=150, verbose_name="Nombre")
    codename = models.CharField(max_length=100, unique=True, verbose_name="Código interno")
    description = models.TextField(blank=True, verbose_name="Descripción")

    class Meta:
        verbose_name = "Funcionalidad"
        verbose_name_plural = "Funcionalidades"
        ordering = ['group', 'name']

    def __str__(self):
        return f"{self.group.name} - {self.name}"
