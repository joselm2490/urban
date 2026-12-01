"""
Django settings for urban_saas project (Urban Logistics Multi-Tenant SaaS).
Built on Django 5.2+ with PostGIS, Django Unfold, Tailwind CSS, OSRM, and SSE.
"""
import os
import time
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / '.env')

SECRET_KEY = os.environ.get('SECRET_KEY', 'urban-dev-secret-key-change-me')
DEBUG = os.environ.get('DEBUG', 'True').lower() in ('true', '1', 'yes', 't')

raw_hosts = os.environ.get('ALLOWED_HOSTS', 'localhost,127.0.0.1,0.0.0.0')
ALLOWED_HOSTS = [h.strip() for h in raw_hosts.split(',') if h.strip()]

OSRM_BASE_URL = os.environ.get('OSRM_BASE_URL', 'https://router.project-osrm.org').rstrip('/')
USD_RATE_API_URL = os.environ.get('USD_RATE_API_URL', 'https://ve.dolarapi.com/v1/dolares/oficial')
RATELIMIT_ENABLED = os.environ.get('RATELIMIT_ENABLED', 'True').lower() in ('true', '1', 'yes', 't')
DEMO_MODE = os.environ.get('DEMO_MODE', 'True').lower() in ('true', '1', 'yes', 't')

INSTALLED_APPS = [
    'unfold',
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.postgres',
    'django.contrib.gis',
    'logistics',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'logistics.middleware.TenantMiddleware',
]

ROOT_URLCONF = 'urban_saas.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'logistics.context_processors.tenant_config',
                'logistics.context_processors.role_context',
                'logistics.context_processors.exchange_rate_context',
            ],
        },
    },
]

WSGI_APPLICATION = 'urban_saas.wsgi.application'
ASGI_APPLICATION = 'urban_saas.asgi.application'

DATABASES = {
    'default': {
        'ENGINE': 'django.contrib.gis.db.backends.postgis',
        'NAME': os.environ.get('DB_NAME', 'urban_logistics_db'),
        'USER': os.environ.get('DB_USER', 'postgres'),
        'PASSWORD': os.environ.get('DB_PASSWORD', 'postgres'),
        'HOST': os.environ.get('DB_HOST', 'db'),
        'PORT': os.environ.get('DB_PORT', '5432'),
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'es-ve'
TIME_ZONE = 'America/Caracas'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATIC_BUILD_VERSION = str(int(time.time()))

MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

AUTH_USER_MODEL = 'logistics.User'
LOGIN_URL = '/login/'
LOGIN_REDIRECT_URL = '/panel/'
LOGOUT_REDIRECT_URL = '/'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
CSRF_FAILURE_VIEW = 'urban_saas.views.custom_csrf_failure'
X_FRAME_OPTIONS = 'SAMEORIGIN'

DEFAULT_CSRF_ORIGINS = [
    'http://localhost',
    'http://127.0.0.1',
    'http://localhost:8000',
    'http://127.0.0.1:8000',
    'http://localhost:8001',
    'http://127.0.0.1:8001',
]
env_csrf = os.environ.get('CSRF_TRUSTED_ORIGINS', '')
CSRF_TRUSTED_ORIGINS = DEFAULT_CSRF_ORIGINS + [
    o.strip() for o in env_csrf.split(',') if o.strip() and o.strip() not in DEFAULT_CSRF_ORIGINS
]

UNFOLD = {
    "SITE_TITLE": "Urban Logistics SaaS",
    "SITE_HEADER": "Urban SaaS Admin",
    "SITE_URL": "/",
    "COLORS": {
        "primary": {
            "50": "#eff6ff",
            "100": "#dce1ff",
            "200": "#b6c4ff",
            "300": "#90a8ff",
            "400": "#6084ff",
            "500": "#0f3d91",
            "600": "#0b2e70",
            "700": "#082254",
            "800": "#05173b",
            "900": "#030e24",
        },
    },
}
