import logging

import structlog

from config.env import env, read_secret, read_service_token

SECRET_KEY = read_secret(env.secret_key_file)
DEBUG = env.debug
ALLOWED_HOSTS = env.allowed_hosts

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "rest_framework",
    "drf_spectacular",
    "payments",
]

MIDDLEWARE = [
    "django_prometheus.middleware.PrometheusBeforeMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django_prometheus.middleware.PrometheusAfterMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": str(env.sim_db_path)}}

USE_TZ = True
TIME_ZONE = "UTC"
USE_I18N = False
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

SERVICE_TOKEN = read_service_token(env.service_token_file)
SIM_SLOW_SECONDS = env.sim_slow_seconds
# NFR-094 build identity (config/build_info.py). Read at call time from django.conf.settings, not by importing
# config.env, so contracts/generate_openapi.py can import config.urls without the simulator's required secret paths.
BUILD_IDENTITY = {
    "git_sha": env.git_sha,
    "build_run_id": env.build_run_id,
    "build_time": env.build_time,
    "image_ref": env.image_ref,
}

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["payments.api.auth.ServiceTokenAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "UNAUTHENTICATED_USER": None,
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
}

SPECTACULAR_SETTINGS = {
    "TITLE": "MetroIsJustABus simulated payment API",
    "VERSION": "1.0.0",
    "ENUM_NAME_OVERRIDES": {
        "PaymentDecisionEnum": ["APPROVED", "DECLINED"],
        "PaymentInspectionStatusEnum": ["APPROVED", "DECLINED", "ERRORED"],
    },
}

structlog.configure(
    processors=[
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.JSONRenderer(),
    ],
    wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
)

# Prometheus metrics (NFR-071). Multiprocess mode when PROMETHEUS_MULTIPROC_DIR is set (gunicorn, 2 workers).
PROMETHEUS_MULTIPROC_DIR = env.prometheus_multiproc_dir
if PROMETHEUS_MULTIPROC_DIR:
    PROMETHEUS_MULTIPROC_DIR.mkdir(parents=True, exist_ok=True)
PROMETHEUS_EXPORT_MIGRATIONS = False
