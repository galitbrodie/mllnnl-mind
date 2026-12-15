"""Settings for mllnnl mind.

Every secret comes from the environment. Nothing sensitive lives in this file.
Local development reads a `.env` file (git-ignored); Render reads its own
environment variables.
"""

import os
from pathlib import Path

import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Tiny .env loader so we don't need another dependency."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(BASE_DIR / ".env")


def env(name: str, default: str | None = None, required: bool = False) -> str:
    value = os.environ.get(name) or default  # a blank value counts as unset
    if required and not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value or ""


def env_bool(name: str, default: bool = False) -> bool:
    return env(name, str(default)).lower() in {"1", "true", "yes", "on"}


DEBUG = env_bool("DEBUG", False)

# In production SECRET_KEY must be set. Locally a throwaway key is fine.
SECRET_KEY = env("SECRET_KEY") or ("insecure-local-only" if DEBUG else env("SECRET_KEY", required=True))

ALLOWED_HOSTS = [h for h in env("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h]
CSRF_TRUSTED_ORIGINS = [o for o in env("CSRF_TRUSTED_ORIGINS", "").split(",") if o]
# Render sets RENDER_EXTERNAL_HOSTNAME (the .onrender.com address); accept it alongside the custom domain.
if env("RENDER_EXTERNAL_HOSTNAME"):
    ALLOWED_HOSTS.append(env("RENDER_EXTERNAL_HOSTNAME"))
    CSRF_TRUSTED_ORIGINS.append(f"https://{env('RENDER_EXTERNAL_HOSTNAME')}")

# Public base URL, used in the privacy policy and data deletion status links.
PUBLIC_BASE_URL = env("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")

# --- Meta -----------------------------------------------------------------
META_APP_ID = env("META_APP_ID")
META_APP_SECRET = env("META_APP_SECRET")
META_WEBHOOK_VERIFY_TOKEN = env("META_WEBHOOK_VERIFY_TOKEN")
META_GRAPH_VERSION = env("META_GRAPH_VERSION", "v24.0")
META_SYSTEM_USER_TOKEN = env("META_SYSTEM_USER_TOKEN")  # secret: .env / Render only
META_BUSINESS_ID = env("META_BUSINESS_ID", "562411333869443")  # mllnnl business portfolio
META_TEST_PAGE_ID = env("META_TEST_PAGE_ID", "524083294368914")  # mllnnl Facebook Page
META_AD_ACCOUNT_ID = env("META_AD_ACCOUNT_ID")  # act_..., for ads_read
# Shows a "Draft for legal review" banner on the policy pages until legal signs off.
POLICY_DRAFT = env_bool("POLICY_DRAFT", True)

# Master switch. Until this is true the app never calls Meta to post, hide or
# subscribe anything, whatever else is configured. Galit flips it, not code.
LIVE_ACTIONS_ENABLED = env_bool("LIVE_ACTIONS_ENABLED", False)
# Second switch: even with live actions on, only these workspace slugs may post, hide or subscribe.
# Comma-separated, e.g. "mllnnl-test". Empty = none. Add a client only after Galit's go-ahead.
LIVE_WORKSPACES = [s.strip() for s in env("LIVE_WORKSPACES", "").split(",") if s.strip()]

# Workspaces whose comments come in, before any live actions: their Pages may subscribe to Meta's
# webhooks and the worker checks them for new comments every few minutes. Reading only; posting,
# hiding and deleting still need both switches above. Comma-separated slugs, e.g. "mllnnl-test".
# Live workspaces always count. Add a client only after Galit's go-ahead.
INBOX_WORKSPACES = [s.strip() for s in env("INBOX_WORKSPACES", "").split(",") if s.strip()]
# Minutes between the worker's checks for new comments (catches any webhook Meta didn't send).
COMMENT_CHECK_MINUTES = int(env("COMMENT_CHECK_MINUTES", "3"))


# The new two-pane inbox, while it's being tried out. Comma-separated usernames, or "*" for everyone.
# Empty = everyone keeps the current inbox. Anyone can still open the other one with ?inbox=new / ?inbox=classic.
NEW_INBOX_USERS = [s.strip() for s in env("NEW_INBOX_USERS", "").split(",") if s.strip()]

# --- AI ---------------------------------------------------------------------
# Credentials: ANTHROPIC_API_KEY in the environment (never in this file).
AI_MODEL = env("AI_MODEL", "claude-opus-5-5")
AI_EFFORT = env("AI_EFFORT", "medium")

# --- Email ------------------------------------------------------------------
# Locally emails print to the console. On Render, set EMAIL_HOST etc. (e.g. Postmark SMTP).
EMAIL_BACKEND = env("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
EMAIL_HOST = env("EMAIL_HOST")
EMAIL_PORT = int(env("EMAIL_PORT", "587"))
EMAIL_HOST_USER = env("EMAIL_HOST_USER")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "mind@mlln.nl")
# mllnnl people who hear about broken connections for every client.
OPS_EMAILS = [e for e in env("OPS_EMAILS", "").split(",") if e]

# --- Token encryption -------------------------------------------------------
# A Fernet key (base64, 32 bytes). Generate with:
#   uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# Several keys separated by commas allow rotation: the first encrypts, all decrypt.
TOKEN_ENCRYPTION_KEYS = [k for k in env("TOKEN_ENCRYPTION_KEYS", "").split(",") if k]

# --- Privacy / retention ----------------------------------------------------
# Days to keep a commenter's text and name before blanking them. Our own
# actions (who approved what, what we posted) are kept. Placeholder until
# Galit confirms the number.
COMMENTER_DATA_RETENTION_DAYS = int(env("COMMENTER_DATA_RETENTION_DAYS", "365"))
PRIVACY_CONTACT_EMAIL = env("PRIVACY_CONTACT_EMAIL", "privacy@mlln.nl")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "core",
    "meta",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context_processors.site",
                "core.context_processors.rail",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# Postgres on Render via DATABASE_URL; SQLite locally and in tests.
DATABASES = {
    "default": dj_database_url.config(
        default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}",
        conn_max_age=600,
    )
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
LANGUAGES = [("en", "English"), ("he", "Hebrew")]
TIME_ZONE = "America/New_York"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LOGIN_URL = "/accounts/login/"

# Sign in with Google (optional). Secret: .env / Render only.
GOOGLE_CLIENT_ID = env("GOOGLE_CLIENT_ID")
GOOGLE_CLIENT_SECRET = env("GOOGLE_CLIENT_SECRET")
LOGIN_REDIRECT_URL = "/w/"

if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 60 * 60 * 24 * 30
    SECURE_CONTENT_TYPE_NOSNIFF = True

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"redact": {"()": "core.logredact.RedactSecrets"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "filters": ["redact"]}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", "INFO")},
    # httpx logs every request URL at INFO, and Meta's URLs carry the access token.
    "loggers": {
        "httpx": {"level": "WARNING"},
        "httpcore": {"level": "WARNING"},
    },
}
