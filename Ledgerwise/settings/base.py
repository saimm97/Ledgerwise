# Ledgerwise/settings/base.py
import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent.parent

# Load environment variables
load_dotenv(BASE_DIR / ".env")


def env_bool(name, default=False):
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def env_list(name, default=""):
    return [item.strip() for item in os.getenv(name, default).split(",") if item.strip()]


def require_env(name):
    """Fail at start-up, with a clear message, instead of running with a missing secret."""
    value = os.getenv(name)
    if not value:
        raise ImproperlyConfigured(f"The {name} environment variable is required.")
    return value


# SECURITY
# Debug is OFF unless explicitly switched on, so a forgotten setting can never expose debug pages.
DEBUG = env_bool("DJANGO_DEBUG", False)

if DEBUG:
    SECRET_KEY = os.getenv("SECRET_KEY", "django-insecure-development-only-key")
else:
    SECRET_KEY = require_env("SECRET_KEY")

ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "localhost,127.0.0.1" if DEBUG else "")
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")

# HTTPS hardening. Turn on with HTTPS_ONLY=True once the site is served over HTTPS.
HTTPS_ONLY = env_bool("HTTPS_ONLY", False)
SESSION_COOKIE_SECURE = HTTPS_ONLY
CSRF_COOKIE_SECURE = HTTPS_ONLY
SESSION_COOKIE_HTTPONLY = True
SECURE_SSL_REDIRECT = HTTPS_ONLY
# Health checks come from the load balancer or Docker over plain HTTP; they must not be redirected.
SECURE_REDIRECT_EXEMPT = [r"^health/"]
SECURE_HSTS_SECONDS = int(os.getenv("SECURE_HSTS_SECONDS", "31536000")) if HTTPS_ONLY else 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = HTTPS_ONLY
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
# Set TRUST_PROXY_SSL_HEADER=True only behind a proxy that sets X-Forwarded-Proto itself (nginx, an AWS load balancer).
# How many trusted proxies / load balancers sit in front of the app (0 = none). Used to find the visitor's
# real address for the login lockout. A wrong number lets visitors fake their address, so set it exactly.
TRUSTED_PROXY_COUNT = int(os.getenv("TRUSTED_PROXY_COUNT", "0"))

# Sign people out after a period of inactivity. Every request renews the clock.
SESSION_IDLE_MINUTES = int(os.getenv("SESSION_IDLE_MINUTES", "60"))
SESSION_COOKIE_AGE = SESSION_IDLE_MINUTES * 60
SESSION_SAVE_EVERY_REQUEST = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"

# Content-Security-Policy: the browser only runs scripts from this site. Set CSP_REPORT_ONLY=True to log
# violations in the browser console without blocking while you check a new page; CSP_ENABLED=False turns it off.
CSP_ENABLED = env_bool("CSP_ENABLED", True)
CSP_REPORT_ONLY = env_bool("CSP_REPORT_ONLY", False)

# The Django admin is a high-value target: serve it from a URL of your choosing (no leading slash, ends with /).
ADMIN_URL = os.getenv("ADMIN_URL", "admin/").strip().lstrip("/")
if ADMIN_URL and not ADMIN_URL.endswith("/"):
    ADMIN_URL += "/"

if env_bool("TRUST_PROXY_SSL_HEADER", False):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Applications
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'accounts',
    'operations',
    'workforce',
    'finance',
    'agent',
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
    'Ledgerwise.security.SecurityHeadersMiddleware',
    'Ledgerwise.middleware.FriendlyErrorPagesMiddleware',
]

CSRF_FAILURE_VIEW = 'Ledgerwise.views.csrf_failure'

ROOT_URLCONF = 'Ledgerwise.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / "templates"],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'Ledgerwise.security.csp_nonce',
            ],
        },
    },
]

WSGI_APPLICATION = 'Ledgerwise.wsgi.application'

# Auth
AUTH_USER_MODEL = 'accounts.User'

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "dashboard"
LOGOUT_REDIRECT_URL = "home"

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# Internationalization
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

# Static files
# Uploaded files (profile pictures). Served only through a login-checked view, never directly.
MEDIA_ROOT = Path(os.getenv("MEDIA_ROOT", BASE_DIR / "media"))
DATA_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024

STATIC_URL = 'static/'
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}

# Cache (also used by the login throttle). Redis when REDIS_URL is set, otherwise per-process memory.
if os.getenv("REDIS_URL"):
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": os.environ["REDIS_URL"]}}
else:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

# Default primary key
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Email. With no SMTP login and DEBUG on, emails are printed to the server log instead of being sent,
# so "forgot password" can be tried locally without a mail account.
EMAIL_HOST = os.getenv("EMAIL_HOST", "smtp.gmail.com")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
EMAIL_TIMEOUT = 10
EMAIL_BACKEND = os.getenv("EMAIL_BACKEND") or (
    "django.core.mail.backends.console.EmailBackend" if DEBUG and not EMAIL_HOST_USER
    else "django.core.mail.backends.smtp.EmailBackend"
)
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL") or (
    f"Ledgerwise <{EMAIL_HOST_USER}>" if EMAIL_HOST_USER else "Ledgerwise <no-reply@localhost>"
)
# A password-reset link stops working after one hour (and as soon as the password changes).
PASSWORD_RESET_TIMEOUT = 60 * 60

# Celery defaults (can override per env)
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = "UTC"

# Runs every day: raises a shortfall alert for any closed month that landed below its target.
CELERY_BEAT_SCHEDULE = {
    "check-monthly-shortfalls": {"task": "finance.tasks.check_monthly_shortfalls", "schedule": 24 * 60 * 60},
}

# AI assistant. Switch the provider and model with the .env file only (see agent/llm.py).
AGENT_ENABLED = env_bool("AGENT_ENABLED", True)
AGENT_PROVIDER = os.getenv("AGENT_PROVIDER", "gemini").strip().lower()      # gemini, anthropic or openai
AGENT_MODEL = os.getenv("AGENT_MODEL", "").strip()                         # empty = the provider's default model
AGENT_API_KEY = os.getenv("AGENT_API_KEY", "").strip()                     # or GEMINI_API_KEY / ANTHROPIC_API_KEY / OPENAI_API_KEY
AGENT_QUESTIONS_PER_HOUR = int(os.getenv("AGENT_QUESTIONS_PER_HOUR", "30"))
AGENT_TIMEOUT_SECONDS = int(os.getenv("AGENT_TIMEOUT_SECONDS", "60"))
