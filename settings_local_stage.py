# -*- coding: utf-8 -*-

import logging
import os
import datetime
import json

import boto3
from botocore.exceptions import ClientError

from olympia.lib.settings_base import * # noqa


# AWS Secrets Manager helper
_secrets_cache = {}

def get_secret(secret_name, region_name="us-west-2"):
    """Retrieve a secret from AWS Secrets Manager with caching."""
    if secret_name in _secrets_cache:
        return _secrets_cache[secret_name]

    client = boto3.client(service_name='secretsmanager', region_name=region_name)
    try:
        response = client.get_secret_value(SecretId=secret_name)
        if 'SecretBinary' in response:
            secret = response['SecretBinary']
        else:
            secret = response['SecretString']
            try:
                secret = json.loads(secret)
            except json.JSONDecodeError:
                pass
        _secrets_cache[secret_name] = secret
        return secret
    except ClientError as e:
        raise Exception(f"Failed to retrieve secret {secret_name}: {e}")


# -----------------------------------------------------------------------------
# Bootstrap safety toggle
# -----------------------------------------------------------------------------
# When BOOTSTRAP_SAFE is true we deliberately use RO database credentials
# (if present) so that even if something accidentally starts, MySQL itself
# enforces read-only access
BOOTSTRAP_SAFE = env.bool("BOOTSTRAP_SAFE", default=False)
MYSQL_SECRET_NAME = "atn/stage/mysql_ro" if BOOTSTRAP_SAFE else "atn/stage/mysql"


# Retrieve secrets from AWS Secrets Manager
_email_url_secret = get_secret('atn/stage/email_url')
_mysql_secret = get_secret(MYSQL_SECRET_NAME)
_inbound_email_secret = get_secret('atn/stage/inbound_email')
_django_secret = get_secret('atn/stage/django_secret_key')
_celery_broker_secret = get_secret('atn/stage/celery_broker')
_recaptcha_secret = get_secret('atn/stage/recaptcha')
_fxa_secret = get_secret('atn/stage/fxa')
_cache_host_secret = get_secret('atn/stage/cache_host')
_celery_result_backend_secret = get_secret('atn/stage/celery_result_backend')
_es_host_secret = get_secret('atn/stage/elasticsearch_host')


EMAIL_URL = env.email_url('EMAIL_URL', default=_email_url_secret)
EMAIL_HOST = EMAIL_URL['EMAIL_HOST']
EMAIL_PORT = EMAIL_URL['EMAIL_PORT']
EMAIL_BACKEND = EMAIL_URL['EMAIL_BACKEND']
EMAIL_HOST_USER = EMAIL_URL['EMAIL_HOST_USER']
EMAIL_HOST_PASSWORD = EMAIL_URL['EMAIL_HOST_PASSWORD']
EMAIL_USE_TLS = True
EMAIL_QA_ALLOW_LIST = ''
EMAIL_DENY_LIST = ''

SEND_REAL_EMAIL = False
ENV = 'tbstage'
DEBUG = True
DEBUG_PROPAGATE_EXCEPTIONS = True
SESSION_COOKIE_SECURE = True
ENABLE_ADDON_SIGNING = False

API_THROTTLE = False

CDN_HOST = 'https://addons-stage.thunderbird.net'
DOMAIN = 'addons-stage.thunderbird.net'

SERVER_EMAIL = 'thunderbird-seamonkey-ops@mozilla.com'
SITE_URL = 'https://' + DOMAIN
SERVICES_URL = 'https://services.addons-stage.thunderbird.net'
STATIC_URL = '%s/static/' % CDN_HOST
MEDIA_URL = '%s/user-media/' % CDN_HOST

SESSION_COOKIE_DOMAIN = ".%s" % DOMAIN

# Filter IP addresses of allowed clients that can post email through the API.
# This is normally blank on production.
ALLOWED_CLIENTS_EMAIL_API = []
# Auth token required to authorize inbound email.
INBOUND_EMAIL_SECRET_KEY = _inbound_email_secret['secret_key']
# Validation key we need to send in POST response.
INBOUND_EMAIL_VALIDATION_KEY = _inbound_email_secret['validation_key']
# Domain emails should be sent to.
INBOUND_EMAIL_DOMAIN = 'addons-stage.thunderbird.net'

NETAPP_STORAGE_ROOT = env('NETAPP_STORAGE_ROOT')
NETAPP_STORAGE = NETAPP_STORAGE_ROOT + '/shared_storage'
GUARDED_ADDONS_PATH = NETAPP_STORAGE_ROOT + '/guarded-addons'
MEDIA_ROOT = NETAPP_STORAGE + '/uploads'

TMP_PATH = os.path.join(NETAPP_STORAGE, 'tmp')
PACKAGER_PATH = os.path.join(TMP_PATH, 'packager')

ADDONS_PATH = NETAPP_STORAGE_ROOT + '/files'

# Must be forced in settings because name => path can't be dyncamically
# computed: reviewer_attachmentS VS reviewer_attachment.
# TODO: rename folder on file system.
# (One can also just rename the setting, but this will not be consistent
# with the naming scheme.)
REVIEWER_ATTACHMENTS_PATH = MEDIA_ROOT + '/reviewer_attachment'

FILESYSTEM_CACHE_ROOT = NETAPP_STORAGE_ROOT + '/cache'

# VersionCheck uses the raw credentials. Both Django aliases and VersionCheck
# use the stage primary. The old replica hostname, database.services.atn-stage,
# is in a private hosted zone that the ECS VPC cannot resolve. Reading from
# the primary is acceptable for stage.
SERVICES_DATABASE = {
    'NAME': 'addons_mozilla_org',
    'USER': _mysql_secret['username'],
    'PASSWORD': _mysql_secret['password'],
    'HOST': _mysql_secret['host'],
    'PORT': str(_mysql_secret['port']),
}
_stage_database = dict(
    SERVICES_DATABASE,
    # Olympia's MySQL backend supports its custom model fields.
    ENGINE='olympia.core.db.mysql',
    # Pool our database connections up for 300 seconds.
    CONN_MAX_AGE=300,
    OPTIONS={'sql_mode': 'STRICT_ALL_TABLES'})
DATABASES = {
    # Run all views in a transaction (on master) unless they are decorated not to.
    'default': dict(_stage_database, ATOMIC_REQUESTS=True,
                    TEST={'CHARSET': 'utf8', 'COLLATION': 'utf8_general_ci'}),
    # Do not open a transaction for every view on the slave DB.
    'slave': dict(_stage_database, ATOMIC_REQUESTS=False),
}
SLAVE_DATABASES = ['slave']

CACHE_MIDDLEWARE_KEY_PREFIX = CACHE_KEY_PREFIX

CACHES = {
    'filesystem': {
        'BACKEND': 'django.core.cache.backends.filebased.FileBasedCache',
        'LOCATION': FILESYSTEM_CACHE_ROOT,
    }
}

CACHES['default'] = {
    'LOCATION': [
        _cache_host_secret,
    ]
}
CACHES['default']['TIMEOUT'] = 60
CACHES['default']['BACKEND'] = 'django.core.cache.backends.memcached.MemcachedCache'
CACHES['default']['KEY_PREFIX'] = CACHE_KEY_PREFIX

SECRET_KEY = _django_secret


# Celery
AWS_STATS_S3_BUCKET = 'versioncheck-athena-results-stage'
CELERY_RESULT_BACKEND = _celery_result_backend_secret
CELERY_BROKER_URL = _celery_broker_secret
CELERY_TASK_IGNORE_RESULT = True
CELERY_WORKER_DISABLE_RATE_LIMITS = True
CELERY_BROKER_CONNECTION_TIMEOUT = 0.5

# Always eager to function with no brokers, remove when adding brokers.
CELERY_TASK_ALWAYS_EAGER = False
CELERY_ALWAYS_EAGER = False

LOG_LEVEL = logging.DEBUG

LOGGING['loggers'].update({
    'adi.updatecountsfromfile': {'level': logging.INFO},
    'amqp': {'level': logging.WARNING},
    'raven': {'level': logging.WARNING},
    'requests': {'level': logging.WARNING},
    'z.addons': {'level': logging.DEBUG},
    'z.task': {'level': logging.DEBUG},
    'z.redis': {'level': logging.DEBUG},
    'z.pool': {'level': logging.ERROR},
})

# New Recaptcha V2
NOBOT_RECAPTCHA_PUBLIC_KEY = _recaptcha_secret['public']
NOBOT_RECAPTCHA_PRIVATE_KEY = _recaptcha_secret['private']

ES_TIMEOUT = 60
# Note: there is no separate stage ES domain; amo-tb is shared.
ES_HOSTS = [_es_host_secret]
ES_URLS = ['http://%s' % h for h in ES_HOSTS]
ES_INDEXES = dict((k, '%s_%s' % (v, ENV)) for k, v in ES_INDEXES.items())

# TODO: STATSD
# STATSD_HOST = env('STATSD_HOST')
# STATSD_PREFIX = env('STATSD_PREFIX')

# CEF_PRODUCT = STATSD_PREFIX

NEW_FEATURES = True

CLEANCSS_BIN = 'node_modules/.bin/cleancss'
UGLIFY_BIN = 'node_modules/.bin/uglifyjs'
ADDONS_LINTER_BIN = 'node_modules/.bin/addons-linter'

LESS_PREPROCESS = True

XSENDFILE = False
# The writable web tasks and their Caddy sidecars share this EFS mount.
# During the read-only rollout, Uvicorn serves the task's local files.
CADDY_FILE_ROOT = env('CADDY_FILE_ROOT', default=None)

GOOGLE_ANALYTICS_CREDENTIALS = {} # TODO GOOGLE ANALYTICS
GOOGLE_ANALYTICS_CREDENTIALS['user_agent'] = None
GOOGLE_ANALYTICS_CREDENTIALS['token_expiry'] = datetime.datetime(2013, 1, 3, 1, 20, 16, 45465)  # noqa

GEOIP_URL = 'https://geo.services.mozilla.com'

# django-aesfield calls this module's lookup when it needs the passphrase.
AES_METHOD = __name__


def lookup(key):
    """Resolve the encryption passphrase for legacy developer API credentials."""
    if key != 'api_key:secret':
        raise ValueError('Unknown AES key alias')
    return get_secret('atn/stage/api_key_secret')


# Signing
SIGNING_SERVER = '' # TODO SIGNING SERVER?

SENTRY_DSN = '' # TODO SENTRY

GOOGLE_ANALYTICS_DOMAIN = 'addons-stage.thunderbird.net'

NEWRELIC_ENABLE = False

# The legacy two-field secret uses production FxA. A provider switch supplies
# all three hosts in the same Secrets Manager version as the client pair.
_stage_fxa_config = {
    'client_id': _fxa_secret['client_id'],
    'client_secret': _fxa_secret['client_secret'],
    'content_host': 'https://accounts.firefox.com',
    'oauth_host': 'https://oauth.accounts.firefox.com/v1',
    'profile_host': 'https://profile.accounts.firefox.com/v1',
    'redirect_url': 'https://%s/api/v3/accounts/authenticate/' % DOMAIN,
    'scope': 'profile',
}
_fxa_host_keys = ('content_host', 'oauth_host', 'profile_host')
if any(key in _fxa_secret for key in _fxa_host_keys):
    _stage_fxa_config.update({key: _fxa_secret[key] for key in _fxa_host_keys})

FXA_CONFIG = {
    'default': _stage_fxa_config,
    'internal': {
        'client_id': '',
        'client_secret': '',
        'content_host': 'https://accounts.firefox.com',
        'oauth_host': 'https://oauth.accounts.firefox.com/v1',
        'profile_host': 'https://profile.accounts.firefox.com/v1',
        'redirect_url':
            'https://addons-admin.stage.mozaws.net/fxa-authenticate',
        'scope': 'profile',
    },
    'amo': dict(_stage_fxa_config, skip_register_redirect=True),
}
DEFAULT_FXA_CONFIG_NAME = 'default'
INTERNAL_FXA_CONFIG_NAME = 'internal'
ALLOWED_FXA_CONFIGS = ['default', 'amo']

# cors_endpoint_overrides was removed in the Thunderbird fork;
# CORS is handled via django-cors-headers middleware configuration
# CORS_ENDPOINT_OVERRIDES = cors_endpoint_overrides([...])

VALIDATOR_TIMEOUT = 360

ES_DEFAULT_NUM_SHARDS = 10

READ_ONLY = env.bool("READ_ONLY", default=BOOTSTRAP_SAFE)

# TODO: Github user ?
GITHUB_API_USER = ''
GITHUB_API_TOKEN = ''

RECOMMENDATION_ENGINE_URL = env(
    'RECOMMENDATION_ENGINE_URL',
default='https://taar.stage.mozaws.net/api/recommendations/')

# OVERRIDE
# new base settings below

ALLOWED_HOSTS = [
    '.thunderbird.net',
    '.allizom.org',
    '.mozilla.org',
    '.mozilla.com',
    '.mozilla.net',
    '.mozaws.net',
]

MIDDLEWARE = (
    'olympia.amo.middleware_healthcheck.ALBHealthCheckMiddleware',
) + MIDDLEWARE

FLIGTAR = 'addons+fligtar-rip@thunderbird.net'
THEMES_EMAIL = 'addons+theme-reviews@thunderbird.net'
ABUSE_EMAIL = 'addons+abuse@thunderbird.net'
NOBODY_EMAIL = 'nobody@thunderbird.net'

DEFAULT_APP = 'thunderbird'

# URL paths
# paths for images, e.g. mozcdn.com/amo or '/static'
VAMO_URL = 'https://versioncheck.addons-stage.thunderbird.net'
NEW_PERSONAS_UPDATE_URL = VAMO_URL + '/%(locale)s/themes/update-check/%(id)d'

# TODO Outgoing URL bouncer
REDIRECT_URL = ''
REDIRECT_SECRET_KEY = ''

# Allow URLs from these servers. Use full domain names.
REDIRECT_URL_ALLOW_LIST = ['addons-stage.thunderbird.net']

# Email settings
ADDONS_EMAIL = "Thunderbird Add-ons <nobody@thunderbird.net>"
DEFAULT_FROM_EMAIL = ADDONS_EMAIL

# Please use all lowercase for the deny_list.
EMAIL_DENY_LIST = (
    'nobody@thunderbird.net',
)

# URL for Add-on Validation FAQ.
VALIDATION_FAQ_URL = ('https://wiki.mozilla.org/Add-ons/Reviewers/Guide/'
                      'AddonReviews#Step_2:_Automatic_validation')

# CSP Settings
PROD_CDN_HOST = 'https://addons-stage.thunderbird.net/'
ANALYTICS_HOST = 'https://ssl.google-analytics.com'

CSP_BASE_URI = (
    "'self'",
    # Required for the legacy discovery pane.
    'https://addons-stage.thunderbird.net',
)
CSP_CONNECT_SRC = (
    "'self'",
    'https://sentry.prod.mozaws.net',
)
CSP_FORM_ACTION = (
    "'self'",
    'https://developer.mozilla.org',
)
CSP_FONT_SRC = (
    "'self'",
    PROD_CDN_HOST,
)
CSP_CHILD_SRC = (
    "'self'",
    'https://www.google.com/recaptcha/',
)
CSP_FRAME_SRC = CSP_CHILD_SRC
CSP_IMG_SRC = (
    "'self'",
    'data:',  # Used in inlined mobile css.
    'blob:',  # Needed for image uploads.
    ANALYTICS_HOST,
    PROD_CDN_HOST,
    'https://static.addons.mozilla.net',  # CDN origin server.
    'https://sentry.prod.mozaws.net',
)
CSP_MEDIA_SRC = (
    'https://videos.cdn.mozilla.net',
)
CSP_OBJECT_SRC = ("'none'",)

CSP_SCRIPT_SRC = (
    'https://ssl.google-analytics.com/ga.js',
    'https://www.google.com/recaptcha/',
    'https://www.gstatic.com/recaptcha/',
    PROD_CDN_HOST,
)
CSP_STYLE_SRC = (
    "'self'",
    "'unsafe-inline'",
    PROD_CDN_HOST,
)

# An approved list of domains that the authentication script will redirect to
# upon successfully logging in or out.
VALID_LOGIN_REDIRECTS = {
    'builder': 'https://builder.addons.mozilla.org',
    'builderstage': 'https://builder-addons.allizom.org',
    'buildertrunk': 'https://builder-addons-dev.allizom.org',
}

# Blog URL
DEVELOPER_BLOG_URL = 'http://blog.mozilla.com/addons/feed/'

