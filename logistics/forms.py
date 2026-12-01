from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.gis.geos import Point
from logistics.models import Organization, Branch, TariffRule, Vehicle, User


class CustomAuthenticationForm(AuthenticationForm):
    username = forms.CharField(
        label="Usuario",
        widget=forms.TextInput(attrs={
            'class': 'w-full rounded-lg border-outline-variant bg-surface-container-lowest px-4 py-2.5 text-sm focus:border-primary focus:ring-primary',
            'placeholder': 'Ej: admin_express',
            'autocomplete': 'username',
        }),
    )
    password = forms.CharField(
        label="Contraseña",
        widget=forms.PasswordInput(attrs={
            'class': 'w-full rounded-lg border-outline-variant bg-surface-container-lowest px-4 py-2.5 text-sm focus:border-primary focus:ring-primary',
            'placeholder': '••••••••',
            'autocomplete': 'current-password',
        }),
    )


class OrganizationForm(forms.ModelForm):
    class Meta:
        model = Organization
        fields = [
            'name', 'slug', 'code_prefix', 'rif', 'email', 'phone',
            'address', 'plan', 'primary_color', 'secondary_color',
            'currency_symbol', 'active',
        ]
        widgets = {
            'primary_color': forms.TextInput(attrs={'type': 'color', 'class': 'h-10 w-16 rounded cursor-pointer'}),
            'secondary_color': forms.TextInput(attrs={'type': 'color', 'class': 'h-10 w-16 rounded cursor-pointer'}),
            'address': forms.Textarea(attrs={'rows': 2}),
        }


class BranchForm(forms.ModelForm):
    latitude = forms.FloatField(label="Latitud", initial=10.4806)
    longitude = forms.FloatField(label="Longitud", initial=-66.9036)

    class Meta:
        model = Branch
        fields = [
            'name', 'code', 'state', 'city', 'address', 'phone', 'schedule_hours',
            'is_hub', 'supports_national', 'supports_pickup', 'supports_cod', 'active',
        ]
        widgets = {
            'address': forms.Textarea(attrs={'rows': 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk and self.instance.location:
            self.fields['latitude'].initial = round(self.instance.location.y, 6)
            self.fields['longitude'].initial = round(self.instance.location.x, 6)

    def save(self, commit=True):
        obj = super().save(commit=False)
        lat = self.cleaned_data['latitude']
        lng = self.cleaned_data['longitude']
        obj.location = Point(float(lng), float(lat), srid=4326)
        if commit:
            obj.save()
        return obj


class TariffRuleForm(forms.ModelForm):
    class Meta:
        model = TariffRule
        fields = [
            'name', 'service_level', 'base_price', 'price_per_km',
            'price_per_kg', 'volumetric_divisor', 'insurance_rate_pct',
            'cod_surcharge_pct', 'door_to_door_fee', 'min_price',
            'express_multiplier', 'is_default', 'active',
        ]


class VehicleForm(forms.ModelForm):
    class Meta:
        model = Vehicle
        fields = ['plate', 'brand_model', 'vehicle_type', 'max_capacity_kg', 'home_branch', 'assigned_driver', 'status', 'active']

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        if tenant:
            self.fields['home_branch'].queryset = Branch.all_objects.filter(tenant=tenant, active=True)
            self.fields['assigned_driver'].queryset = User.objects.filter(tenant=tenant, role='driver', is_active=True)


class TenantUserForm(forms.ModelForm):
    password = forms.CharField(
        label="Contraseña",
        required=False,
        widget=forms.PasswordInput(attrs={'placeholder': 'Dejar vacío para no cambiar (en edición)'}),
    )

    class Meta:
        model = User
        fields = ['username', 'first_name', 'last_name', 'email', 'phone', 'role', 'branch', 'is_active']

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['role'].choices = [
            ('company_admin', 'Admin de Empresa'),
            ('dispatcher', 'Operador / Despachador'),
            ('driver', 'Conductor / Repartidor'),
        ]
        if tenant:
            self.fields['branch'].queryset = Branch.all_objects.filter(tenant=tenant, active=True)
        if not self.instance.pk:
            self.fields['password'].required = True
