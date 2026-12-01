# Urban Logistics SaaS — Plataforma Multi-Tenant de Logística, Envíos y Ruteo

SaaS Multi-Tenant construido con **Django 5.2+**, **PostgreSQL 15 + PostGIS**, **Django Unfold**, **Tailwind CSS (MD3)**, **Leaflet**, **OSRM (Routing + TSP Optimization)**, **ReportLab + QR** y **Server-Sent Events (SSE)** en tiempo real.

## Arranque Rápido con Docker

```bash
docker compose up --build -d
```

- **Aplicación Web**: `http://localhost:8001`
- **Tracking Público (sin login)**: `http://localhost:8001/track/`
- **Django Admin (Unfold)**: `http://localhost:8001/admin/`
- **PostgreSQL + PostGIS**: puerto host `5435`

## Credenciales Demo (o Acceso 1-Clic en `/login/`)

| Rol | Usuario | Contraseña | Tenant |
| :--- | :--- | :--- | :--- |
| Super Admin SaaS | `superadmin` | `Demo1234!` | Global SaaS |
| Admin Empresa | `admin_express` | `Demo1234!` | Envíos Express C.A. (`EXP`) |
| Operador / Despachador | `operador_express` | `Demo1234!` | Envíos Express C.A. (`EXP`) |
| Conductor / Repartidor | `repartidor_express` | `Demo1234!` | Envíos Express C.A. (`EXP`) |
| Admin Empresa #2 | `admin_rapido` | `Demo1234!` | Rápido Cargo S.A. (`RAP`) |

## Pruebas Automatizadas

```bash
docker compose exec -T web python manage.py test logistics
```
