import logging

import structlog
from django.core.management.utils import get_random_secret_key

from common.logging import redact_secrets
from config.env import env, read_secret

if env.secret_key_file:
    SECRET_KEY = env.secret_key_file.read_text(encoding="utf-8").strip()
elif env.debug:
    SECRET_KEY = get_random_secret_key()
else:
    raise RuntimeError("SECRET_KEY_FILE must be configured when DEBUG is false.")

DEBUG = env.debug
DATA01_TARGET = env.data01_target
DATA01_PASSWORD = read_secret(env.data01_password_file) if env.data01_password_file else ""
ALLOWED_HOSTS = env.allowed_hosts

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "rest_framework",
    "drf_spectacular",
    "common",
    "outbox",
    "accounts",
    "network",
    "schedules",
    "disruptions",
    "audit",
]

MIDDLEWARE = [
    "django_prometheus.middleware.PrometheusBeforeMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
    "common.correlation.CorrelationIdMiddleware",
    "django_prometheus.middleware.PrometheusAfterMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

if env.postgres_password_file:
    _db_password = env.postgres_password_file.read_text(encoding="utf-8").strip()
elif env.debug:
    _db_password = ""
else:
    raise RuntimeError("POSTGRES_PASSWORD_FILE must be configured when DEBUG is false.")

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "HOST": env.postgres_host,
        "PORT": env.postgres_port,
        "NAME": env.postgres_db,
        "USER": env.postgres_user,
        "PASSWORD": _db_password,
        "OPTIONS": {"connect_timeout": env.postgres_connect_timeout_seconds},
    }
}

# Only Argon2id is enabled so passwords can never be stored with weaker or reversible schemes (NFR-051).
PASSWORD_HASHERS = [
    "accounts.hashers.CoreArgon2PasswordHasher",
]

USE_TZ = True
TIME_ZONE = "UTC"
OPERATING_TIMEZONE = env.operating_timezone
USE_I18N = False
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

JWT_PRIVATE_KEY = read_secret(env.jwt_private_key_file, default="") if env.jwt_private_key_file else ""
JWT_PUBLIC_KEY = read_secret(env.jwt_public_key_file, default="") if env.jwt_public_key_file else ""
JWT_ISSUER = env.jwt_issuer or None
JWT_ACCESS_TTL_SECONDS = env.jwt_access_ttl_seconds
JWT_KEY_ID = env.jwt_key_id

RABBITMQ_HOST = env.rabbitmq_host
RABBITMQ_PORT = env.rabbitmq_port
RABBITMQ_USER = env.rabbitmq_user
RABBITMQ_VHOST = env.rabbitmq_vhost
RABBITMQ_PASSWORD = read_secret(env.rabbitmq_password_file, default="") if env.rabbitmq_password_file else ""
RABBITMQ_SOCKET_TIMEOUT_SECONDS = env.rabbitmq_socket_timeout_seconds
RABBITMQ_STACK_TIMEOUT_SECONDS = env.rabbitmq_stack_timeout_seconds
RABBITMQ_CONNECTION_ATTEMPTS = env.rabbitmq_connection_attempts
RABBITMQ_RETRY_DELAY_SECONDS = env.rabbitmq_retry_delay_seconds
RABBITMQ_HEARTBEAT_SECONDS = env.rabbitmq_heartbeat_seconds
RABBITMQ_BLOCKED_CONNECTION_TIMEOUT_SECONDS = env.rabbitmq_blocked_connection_timeout_seconds

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["common.auth.JWTAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["common.permissions.DenyAll"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "EXCEPTION_HANDLER": "common.errors.exception_handler",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "UNAUTHENTICATED_USER": None,
}

SPECTACULAR_SETTINGS = {
    "TITLE": "MetroIsJustABus core API",
    "VERSION": "1.0.0",
    "SERVE_PERMISSIONS": ["rest_framework.permissions.AllowAny"],
    "SERVE_AUTHENTICATION": [],
    "ENUM_NAME_OVERRIDES": {
        "UserStatusEnum": [("ACTIVE", "Active"), ("DISABLED", "Disabled")],
        "NetworkStatusEnum": [("ACTIVE", "Active"), ("INACTIVE", "Inactive")],
        "DisruptionStatusEnum": [("PLANNED", "Planned"), ("ACTIVE", "Active"), ("CLOSED", "Closed")],
        "DisruptionTypeEnum": [
            ("DELAY", "Delay"),
            ("CANCELLATION", "Cancellation"),
            ("DIVERSION", "Diversion"),
            ("OTHER", "Other"),
        ],
        "DisruptionSourceEnum": [("STAFF", "Staff"), ("SIMULATOR", "Simulator")],
        "DisruptionChangeActionEnum": [("REGISTERED", "Registered"), ("UPDATED", "Updated"), ("CLOSED", "Closed")],
        "ScheduleStatusEnum": [("DRAFT", "Draft"), ("PUBLISHED", "Published"), ("RETIRED", "Retired")],
        "ScheduleVariantConditionEnum": [
            ("WEEKLY", "Weekly"),
            ("HOLIDAY", "Holiday"),
            ("SPECIAL_DATE", "Special Date"),
        ],
        "TripOperationalStatusEnum": [
            ("ON_TIME", "On Time"),
            ("DELAYED", "Delayed"),
            ("CANCELLED", "Cancelled"),
            ("DIVERTED", "Diverted"),
        ],
    },
}

structlog.configure(
    processors=[
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        redact_secrets,
        structlog.processors.format_exc_info,
        structlog.processors.JSONRenderer(),
    ],
    wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
)

# Prometheus metrics (NFR-071). Multiprocess mode when PROMETHEUS_MULTIPROC_DIR is set (gunicorn, 2 workers).
PROMETHEUS_MULTIPROC_DIR = env.prometheus_multiproc_dir
if PROMETHEUS_MULTIPROC_DIR:
    PROMETHEUS_MULTIPROC_DIR.mkdir(parents=True, exist_ok=True)
PROMETHEUS_EXPORT_MIGRATIONS = False
