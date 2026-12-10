import logging

import structlog

from common.logging import redact_secrets
from config.env import env, read_secret

SECRET_KEY = (
    read_secret(env.secret_key_file, default="ticketing-test-secret-key-32charslong")
    if env.secret_key_file
    else "ticketing-test-secret-key-32charslong"
)
DEBUG = env.debug
DATA01_TARGET = env.data01_target
ALLOWED_HOSTS = env.allowed_hosts

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "rest_framework",
    "drf_spectacular",
    "common",
    "outbox",
    "ticket_types",
    "tickets",
    "purchases",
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

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "HOST": env.postgres_host,
        "PORT": env.postgres_port,
        "NAME": env.postgres_db,
        "USER": env.postgres_user,
        "PASSWORD": read_secret(env.postgres_password_file, default="") if env.postgres_password_file else "",
        "OPTIONS": {"connect_timeout": env.postgres_connect_timeout_seconds},
    }
}

USE_TZ = True
TIME_ZONE = "UTC"
USE_I18N = False
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

JWT_PUBLIC_KEY = read_secret(env.jwt_public_key_file, default="") if env.jwt_public_key_file else ""
JWT_ISSUER = env.jwt_issuer or None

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
HTTP_CONNECT_TIMEOUT_SECONDS = env.http_connect_timeout_seconds
HTTP_READ_TIMEOUT_SECONDS = env.http_read_timeout_seconds

PAYMENT_SIM_URL = env.payment_sim_url
PAYMENT_SIM_TOKEN = read_secret(env.payment_sim_token_file, default="") if env.payment_sim_token_file else ""
VALIDATOR_TOKEN = read_secret(env.validator_token_file, default="") if env.validator_token_file else ""

PURCHASE_LEASE_SECONDS = env.purchase_lease_seconds
PURCHASE_RETRY_AFTER_SECONDS = env.purchase_retry_after_seconds
PURCHASE_RECONCILE_BACKOFF_BASE_SECONDS = env.purchase_reconcile_backoff_base_seconds
PURCHASE_RECONCILE_BACKOFF_CAP_SECONDS = env.purchase_reconcile_backoff_cap_seconds
PURCHASE_RECONCILE_POLL_INTERVAL_SECONDS = env.purchase_reconcile_poll_interval_seconds
PURCHASE_RECONCILE_BATCH_SIZE = env.purchase_reconcile_batch_size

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
    "TITLE": "MetroIsJustABus ticketing API",
    "VERSION": "1.0.0",
    "SERVE_PERMISSIONS": ["rest_framework.permissions.AllowAny"],
    "SERVE_AUTHENTICATION": [],
    "ENUM_NAME_OVERRIDES": {
        "StaffTicketTypeResponseStatusEnum": [("ACTIVE", "ACTIVE"), ("RETIRED", "RETIRED")],
        # Ticket lifecycle states, shared by the passenger ticket and the staff lookup (FR-034, FR-084).
        "TicketResponseStatusEnum": [
            ("ISSUED", "ISSUED"),
            ("ACTIVE", "ACTIVE"),
            ("USED_UP", "USED_UP"),
            ("EXPIRED", "EXPIRED"),
            ("CANCELLED", "CANCELLED"),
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
