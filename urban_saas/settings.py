"""
Django settings for urban_saas project (Urban Logistics Multi-Tenant SaaS).
Built on Django 5.2+ with PostGIS, Django Unfold, Tailwind CSS, OSRM, and SSE.
"""
import os
import time
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / '.env')

SECRET_KEY = os.environ.get('SECRET_KEY', 'urban-dev-secret-key-change-me')
_default_debug = 'False' if (os.environ.get('VERCEL') or os.environ.get('VERCEL_ENV')) else 'True'
DEBUG = os.environ.get('DEBUG', _default_debug).lower() in ('true', '1', 'yes', 't')

raw_hosts = os.environ.get('ALLOWED_HOSTS', 'localhost,127.0.0.1,0.0.0.0,.vercel.app')
ALLOWED_HOSTS = [h.strip() for h in raw_hosts.split(',') if h.strip()]
if '.vercel.app' not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append('.vercel.app')
vercel_url = os.environ.get('VERCEL_URL', '').strip()
if vercel_url and vercel_url not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(vercel_url)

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

def _build_database_config():
    database_url = (os.environ.get('DATABASE_URL') or '').strip()
    if database_url:
        parsed = urlparse(database_url)
        qs = parse_qs(parsed.query)
        options = {}
        if 'sslmode' in qs and qs['sslmode']:
            options['sslmode'] = qs['sslmode'][0]
        elif parsed.hostname and parsed.hostname not in ('localhost', '127.0.0.1', 'db'):
            options['sslmode'] = 'require'
        cfg = {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': unquote(parsed.path.lstrip('/')) or 'postgres',
            'USER': unquote(parsed.username or ''),
            'PASSWORD': unquote(parsed.password or ''),
            'HOST': parsed.hostname or 'localhost',
            'PORT': str(parsed.port or 5432),
            'CONN_MAX_AGE': 0,
        }
        if options:
            cfg['OPTIONS'] = options
        return cfg
    return {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.environ.get('DB_NAME', 'urban_logistics_db'),
        'USER': os.environ.get('DB_USER', 'postgres'),
        'PASSWORD': os.environ.get('DB_PASSWORD', 'postgres'),
        'HOST': os.environ.get('DB_HOST', 'db'),
        'PORT': os.environ.get('DB_PORT', '5432'),
    }


DATABASES = {
    'default': _build_database_config()
}

_redis_url = (os.environ.get('REDIS_URL') or os.environ.get('UPSTASH_REDIS_URL') or '').strip()
if _redis_url:
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.redis.RedisCache',
            'LOCATION': _redis_url,
            'KEY_PREFIX': 'urban',
        }
    }
else:
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
            'LOCATION': 'urban-default-cache',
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
STORAGES = {
    'default': {
        'BACKEND': 'django.core.files.storage.FileSystemStorage',
    },
    'staticfiles': {
        'BACKEND': 'whitenoise.storage.CompressedStaticFilesStorage',
    },
}

SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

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
    'https://*.vercel.app',
]
if vercel_url:
    DEFAULT_CSRF_ORIGINS.append(f'https://{vercel_url}')
env_csrf = os.environ.get('CSRF_TRUSTED_ORIGINS', '')
CSRF_TRUSTED_ORIGINS = DEFAULT_CSRF_ORIGINS + [
    o.strip() for o in env_csrf.split(',') if o.strip() and o.strip() not in DEFAULT_CSRF_ORIGINS
]

UNFOLD = {
    "SITE_TITLE": "UrbiKargo — Logística Urbana",
    "SITE_HEADER": "UrbiKargo Admin",
    "SITE_ICON": "/static/favicon.svg",
    "SITE_URL": "/",
    "COLORS": {
        "primary": {
            "50": "#FFF5F0",
            "100": "#FFE5D9",
            "200": "#FFC7AD",
            "300": "#FFA17A",
            "400": "#FF7438",
            "500": "#FF4D00",
            "600": "#E04400",
            "700": "#B83700",
            "800": "#8F2B00",
            "900": "#661F00",
        },
    },
}

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
        },
    },
    'loggers': {
        'django.request': {
            'handlers': ['console'],
            'level': 'ERROR',
            'propagate': True,
        },
    },
}
