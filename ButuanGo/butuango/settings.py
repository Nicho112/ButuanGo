"""ButuanGo settings. Defaults to SQLite so the project runs anywhere;
set DATABASE_URL to use PostgreSQL (the production target in the study)."""
import os
from decimal import Decimal
from pathlib import Path
from urllib.parse import unquote, urlparse

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def env_bool(name, default=False):
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


# If no secret key is supplied we assume local development.
DEBUG = env_bool("DJANGO_DEBUG", default="DJANGO_SECRET_KEY" not in os.environ)
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY")
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = "dev-only-insecure-key-do-not-use-in-production"
    else:
        raise ImproperlyConfigured("Set DJANGO_SECRET_KEY when DJANGO_DEBUG is off.")

ALLOWED_HOSTS = [h.strip() for h in os.environ.get(
    "DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1],testserver").split(",") if h.strip()]
CSRF_TRUSTED_ORIGINS = [o.strip() for o in os.environ.get(
    "DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "django.contrib.staticfiles",

    "rest_framework",
    "rest_framework.authtoken",

    "transit",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "butuango.urls"
WSGI_APPLICATION = "butuango.wsgi.application"
AUTH_USER_MODEL = "transit.StaffAdmin"
TEMPLATES = []


def _database():
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        return {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}
    p = urlparse(url)
    if p.scheme in ("postgres", "postgresql", "postgis"):
        return {"ENGINE": "django.db.backends.postgresql", "NAME": unquote(p.path.lstrip("/")),
                "USER": unquote(p.username or ""), "PASSWORD": unquote(p.password or ""),
                "HOST": p.hostname or "", "PORT": str(p.port or ""), "CONN_MAX_AGE": 0}
    if p.scheme == "sqlite":
        return {"ENGINE": "django.db.backends.sqlite3", "NAME": unquote(p.path[1:]) or ":memory:"}
    raise ImproperlyConfigured("Unsupported DATABASE_URL scheme: %s" % p.scheme)

STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}
DATABASES = {"default": _database()}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LANGUAGE_CODE = "en"
TIME_ZONE = "Asia/Manila"
USE_TZ = True

WHITENOISE_ROOT = BASE_DIR / "frontend"
WHITENOISE_INDEX_FILE = True
WHITENOISE_AUTOREFRESH = DEBUG
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_STORAGE = "whitenoise.storage.CompressedManifestStaticFilesStorage"

SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
SECURE_REFERRER_POLICY = "same-origin"
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = env_bool("DJANGO_SSL_REDIRECT", True)
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000

TOKEN_TTL_HOURS = int(os.environ.get("TOKEN_TTL_HOURS", "12"))
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["transit.auth.ExpiringTokenAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.AllowAny"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_THROTTLE_CLASSES": ["rest_framework.throttling.AnonRateThrottle",
                                 "rest_framework.throttling.UserRateThrottle"],
    "DEFAULT_THROTTLE_RATES": {
        "anon": os.environ.get("THROTTLE_ANON", "240/min"),
        "user": os.environ.get("THROTTLE_USER", "600/min"),
        "plan": os.environ.get("THROTTLE_PLAN", "60/min"),
        "login": os.environ.get("THROTTLE_LOGIN", "10/min"),
    },
    "EXCEPTION_HANDLER": "transit.views.api_exception_handler",
}

# ---- Routing engine parameters -------------------------------------------------
# Edge weight w(u,v) = (d(u,v) / v_bar) * 60 + penalty   (Chapter 1, p. 11)
# These are tunable assumptions, not measured DATSCO values.
ROUTING = {
    "CIRCUITY": 1.25,            # road length ~= straight-line distance x factor
    "WALK_SPEED_KMH": 4.5,
    "MAX_WALK_KM": 1.0,          # max walk to/from a boarding point
    "WALK_LINK_KM": 0.25,        # stops closer than this get a walking transfer link
    "WALK_ONLY_KM": 0.3,         # origin/destination this close => just walk
    "MAX_CANDIDATES": 5,         # nearest boarding points considered at each end
    "TRANSFER_PENALTY_MIN": 5.0,
    # Used ONLY when the fare matrix has no row for a leg (result is flagged "formula").
    "FALLBACK_BASE_FARE": Decimal("13.00"),
    "FALLBACK_BASE_KM": 4.0,
    "FALLBACK_PER_KM": Decimal("1.80"),
    # Statutory 20% discount (students, senior citizens, PWD) applied when only a Regular fare exists.
    "DISCOUNT_RATE": Decimal("0.20"),
}
