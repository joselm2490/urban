from django import forms
from django.contrib.auth.forms import AuthenticationForm
from logistics.utils.geo import GeoPoint as Point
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
            'name', 'code', 'branch_type',
            'branch_level', 'region', 'parent_hub',
            'franchise_owner_name', 'franchise_owner_document',
            'franchise_commission_pct', 'franchise_monthly_fee',
            'state', 'city', 'address', 'phone', 'schedule_hours',
            'supports_national', 'supports_pickup', 'supports_cod', 'active',
        ]
        widgets = {
            'address': forms.Textarea(attrs={'rows': 2}),
        }

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        hub_qs = Branch.all_objects.filter(
            active=True,
            branch_level__in=['principal', 'primary'],
        )
        if tenant is not None:
            hub_qs = hub_qs.filter(tenant=tenant)
        elif self.instance and self.instance.tenant_id:
            hub_qs = hub_qs.filter(tenant_id=self.instance.tenant_id)
        if self.instance and self.instance.pk:
            hub_qs = hub_qs.exclude(pk=self.instance.pk)
        self.fields['parent_hub'].queryset = hub_qs.order_by('-is_hub', 'region', 'name')
        self.fields['parent_hub'].empty_label = 'Ninguno (Nivel Principal / Sin Padre)'
        if self.instance and self.instance.pk and self.instance.location:
            self.fields['latitude'].initial = round(self.instance.location.y, 6)
            self.fields['longitude'].initial = round(self.instance.location.x, 6)

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('branch_type') == 'franchise' and not (cleaned.get('franchise_owner_name') or '').strip():
            self.add_error(
                'franchise_owner_name',
                'Para una Sucursal Afiliada (Franquicia) debes indicar el nombre del Titular / Aliado.',
            )
        if cleaned.get('branch_level') == 'principal':
            cleaned['parent_hub'] = None
        return cleaned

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

    def __init__(self, *args, tenant=None, branch=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['home_branch'].required = True
        if tenant:
            branches_qs = Branch.all_objects.filter(tenant=tenant, active=True)
            drivers_qs = User.objects.filter(tenant=tenant, role='driver', is_active=True).select_related('branch')
            if branch is not None:
                branches_qs = branches_qs.filter(pk=branch.pk)
                drivers_qs = drivers_qs.filter(branch=branch)
                self.fields['home_branch'].initial = branch
            self.fields['home_branch'].queryset = branches_qs
            self.fields['assigned_driver'].queryset = drivers_qs

    def clean(self):
        cleaned = super().clean()
        home_branch = cleaned.get('home_branch')
        driver = cleaned.get('assigned_driver')
        if home_branch and driver and driver.branch_id and driver.branch_id != home_branch.id:
            self.add_error(
                'assigned_driver',
                f"El conductor {driver.display_name} pertenece a {driver.branch.name}. "
                f"Asigna un conductor de {home_branch.name} o actualiza su sucursal primero.",
            )
        return cleaned


class TenantUserForm(forms.ModelForm):
    password = forms.CharField(
        label="Contraseña",
        required=False,
        widget=forms.PasswordInput(attrs={'placeholder': 'Dejar vacío para no cambiar (en edición)'}),
    )

    class Meta:
        model = User
        fields = ['username', 'first_name', 'last_name', 'email', 'phone', 'role', 'branch', 'is_active']

    def __init__(self, *args, tenant=None, branch=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['role'].choices = [
            ('company_admin', 'Gerente de Sucursal'),
            ('dispatcher', 'Operador / Taquilla'),
            ('warehouse', 'Depositario / Depósito'),
            ('driver', 'Conductor / Repartidor'),
        ]
        if tenant:
            branches_qs = Branch.all_objects.filter(tenant=tenant, active=True)
            if branch is not None:
                branches_qs = branches_qs.filter(pk=branch.pk)
                self.fields['branch'].initial = branch
                self.fields['branch'].required = True
            self.fields['branch'].queryset = branches_qs
        if not self.instance.pk:
            self.fields['password'].required = True

    def clean(self):
        cleaned = super().clean()
        role = cleaned.get('role')
        branch = cleaned.get('branch')
        cleaned['first_name'] = (cleaned.get('first_name') or '').strip()
        cleaned['last_name'] = (cleaned.get('last_name') or '').strip()
        if role in ('dispatcher', 'warehouse', 'driver') and not branch:
            self.add_error(
                'branch',
                'Los empleados (taquilla, depositarios y conductores) deben estar asociados a una sucursal.',
            )
        return cleaned
