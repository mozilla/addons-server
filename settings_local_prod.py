"""Production settings for the Fargate services."""

import logging
from urllib.parse import urlsplit

from olympia.lib.settings_base import *  # noqa: F403
from olympia.lib.settings_secrets import get_secret

ENV = 'tbprod'
DOMAIN = 'addons.thunderbird.net'
SITE_URL = f'https://{DOMAIN}'
CDN_HOST = SITE_URL
SERVICES_DOMAIN = f'services.{DOMAIN}'
SERVICES_URL = f'https://{SERVICES_DOMAIN}'
VAMO_URL = 'https://versioncheck.addons.thunderbird.net'
NEW_PERSONAS_UPDATE_URL = VAMO_URL + '/%(locale)s/themes/update-check/%(id)d'
STATIC_URL = f'{CDN_HOST}/static/'
MEDIA_URL = f'{CDN_HOST}/user-media/'
ALLOWED_HOSTS = ['.thunderbird.net', *ALLOWED_HOSTS]  # noqa: F405
SESSION_COOKIE_DOMAIN = f'.{DOMAIN}'
SESSION_COOKIE_SECURE = True
REDIRECT_URL = ''
REDIRECT_URL_ALLOW_LIST = [DOMAIN]
RECOMMENDATION_ENGINE_URL = env(  # noqa: F405
    'RECOMMENDATION_ENGINE_URL', default='https://taar.prod.mozaws.net/api/recommendations/'
)
PROD_CDN_HOST = f'{CDN_HOST}/'
CSP_BASE_URI = ("'self'", SITE_URL)
CSP_FONT_SRC = ("'self'", PROD_CDN_HOST)
CSP_CONNECT_SRC = ("'self'", 'https://sentry.prod.mozaws.net')
CSP_IMG_SRC = tuple(  # noqa: F405
    PROD_CDN_HOST if source == 'https://addons.cdn.mozilla.net' else source
    for source in CSP_IMG_SRC
)
CSP_SCRIPT_SRC = tuple(  # noqa: F405
    PROD_CDN_HOST if source == 'https://addons.cdn.mozilla.net' else source
    for source in CSP_SCRIPT_SRC
)
CSP_STYLE_SRC = ("'self'", "'unsafe-inline'", PROD_CDN_HOST)
GOOGLE_ANALYTICS_DOMAIN = DOMAIN
ANALYTICS_HOST = 'https://ssl.google-analytics.com'
NEW_FEATURES = True
VALIDATOR_TIMEOUT = 360
API_THROTTLE = False
SIGNING_SERVER = ''
ENABLE_ADDON_SIGNING = False
ENGAGE_ROBOTS = True
CLEANCSS_BIN = 'node_modules/.bin/cleancss'
UGLIFY_BIN = 'node_modules/.bin/uglifyjs'
ADDONS_LINTER_BIN = 'node_modules/.bin/addons-linter'
MIDDLEWARE = ('olympia.amo.middleware_healthcheck.ALBHealthCheckMiddleware',) + MIDDLEWARE  # noqa: F405

READ_ONLY = env.bool('READ_ONLY', default=True)  # noqa: F405
FARGATE_SECRETS = 'atn/prod/fargate'


def database(secret_name):
    path = f'{FARGATE_SECRETS}/{secret_name}'
    credentials = get_secret(path)
    if not isinstance(credentials, dict) or not all(
        credentials.get(key) for key in ('host', 'port', 'username', 'password')
    ):
        raise ValueError(f'{path} must contain host, port, username and password')
    return {
        'NAME': 'addons_mozilla_org',
        'USER': credentials['username'],
        'PASSWORD': credentials['password'],
        'HOST': credentials['host'],
        'PORT': str(credentials['port']),
    }


def django_database(connection, atomic_requests):
    return dict(
        connection,
        ENGINE='olympia.core.db.mysql',
        CONN_MAX_AGE=300,
        OPTIONS={'charset': 'utf8mb4', 'sql_mode': 'STRICT_ALL_TABLES'},
        ATOMIC_REQUESTS=atomic_requests,
    )


SERVICES_DATABASE = database('mysql_ro')
DATABASES = {
    'default': django_database(
        SERVICES_DATABASE if READ_ONLY else database('mysql'),
        atomic_requests=True,
    ),
    'slave': django_database(SERVICES_DATABASE, atomic_requests=False),
}
SLAVE_DATABASES = ['slave']

NETAPP_STORAGE_ROOT = STORAGE_ROOT  # noqa: F405
NETAPP_STORAGE = SHARED_STORAGE  # noqa: F405
REVIEWER_ATTACHMENTS_PATH = f'{MEDIA_ROOT}/reviewer_attachment'  # noqa: F405
PACKAGER_PATH = f'{TMP_PATH}/packager'  # noqa: F405
XSENDFILE = False
CADDY_FILE_ROOT = env('CADDY_FILE_ROOT', default=None)  # noqa: F405

CACHE_KEY_PREFIX = f'atn-prod-fargate:{CACHE_KEY_PREFIX}'  # noqa: F405
CACHE_MIDDLEWARE_KEY_PREFIX = CACHE_KEY_PREFIX
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.memcached.MemcachedCache',
        'LOCATION': env.list('MEMCACHE_LOCATION'),  # noqa: F405
        'TIMEOUT': 60,
        'KEY_PREFIX': CACHE_KEY_PREFIX,
    },
    'filesystem': {
        'BACKEND': 'django.core.cache.backends.filebased.FileBasedCache',
        'LOCATION': '/tmp/atn-cache' if READ_ONLY else f'{NETAPP_STORAGE_ROOT}/cache',
    },
}

SECRET_KEY = get_secret('atn/prod/django_secret_key')
AES_METHOD = __name__


def lookup(key):
    """Use production's existing passphrase for developer API keys."""
    if key != 'api_key:secret':
        raise ValueError('Unknown AES key alias')
    return get_secret(f'{FARGATE_SECRETS}/api_key_secret')


_smtp = env.email_url('EMAIL_URL', default=get_secret('atn/prod/email_url'))  # noqa: F405
EMAIL_HOST = _smtp['EMAIL_HOST']
EMAIL_PORT = _smtp['EMAIL_PORT']
EMAIL_BACKEND = _smtp['EMAIL_BACKEND']
EMAIL_HOST_USER = _smtp['EMAIL_HOST_USER']
EMAIL_HOST_PASSWORD = _smtp['EMAIL_HOST_PASSWORD']
EMAIL_USE_TLS = True
SEND_REAL_EMAIL = True
SERVER_EMAIL = 'thunderbird-seamonkey-ops@mozilla.com'
NOBODY_EMAIL = 'nobody@thunderbird.net'
ADDONS_EMAIL = f'Thunderbird Add-ons <{NOBODY_EMAIL}>'
DEFAULT_FROM_EMAIL = ADDONS_EMAIL
EMAIL_DENY_LIST = (NOBODY_EMAIL,)
FLIGTAR = 'addons+fligtar-rip@thunderbird.net'
THEMES_EMAIL = 'addons+theme-reviews@thunderbird.net'
ABUSE_EMAIL = 'addons+abuse@thunderbird.net'

_inbound = get_secret('atn/prod/inbound_email')
INBOUND_EMAIL_DOMAIN = DOMAIN
INBOUND_EMAIL_SECRET_KEY = _inbound['secret_key']
INBOUND_EMAIL_VALIDATION_KEY = _inbound['validation_key']
_recaptcha = get_secret('atn/prod/recaptcha')
NOBOT_RECAPTCHA_PUBLIC_KEY = _recaptcha['public']
NOBOT_RECAPTCHA_PRIVATE_KEY = _recaptcha['private']

_fxa = get_secret('atn/prod/fxa')
_fxa_client = {
    'client_id': _fxa['client_id'],
    'client_secret': _fxa['client_secret'],
    'content_host': 'https://accounts.firefox.com',
    'oauth_host': 'https://oauth.accounts.firefox.com/v1',
    'profile_host': 'https://profile.accounts.firefox.com/v1',
    'redirect_url': f'{SITE_URL}/api/v3/accounts/authenticate/',
    'scope': 'profile',
}
FXA_CONFIG = {
    'default': _fxa_client,
    'amo': dict(_fxa_client, skip_register_redirect=True),
}
ALLOWED_FXA_CONFIGS = ['default', 'amo']

ES_HOSTS = [env('ATN_SEARCH_URL')]  # noqa: F405
ES_URLS = ES_HOSTS
ES_VERIFY_CERTS = True
ES_TIMEOUT = 60
ES_DEFAULT_NUM_SHARDS = 10
ES_INDEXES = {key: f'{alias}_{ENV}' for key, alias in ES_INDEXES.items()}  # noqa: F405
ENABLE_ADDON_STATS_INDEX = True

CELERY_BROKER_URL = get_secret(f'{FARGATE_SECRETS}/celery_broker')
# Use the system trust store and verify the broker hostname.
CELERY_BROKER_USE_SSL = {
    'server_hostname': urlsplit(CELERY_BROKER_URL).hostname,
    'context': {'check_hostname': True},
}
CELERY_RESULT_BACKEND = env('CELERY_RESULT_BACKEND')  # noqa: F405
CELERY_BROKER_CONNECTION_TIMEOUT = 0.5
LOG_LEVEL = logging.INFO
