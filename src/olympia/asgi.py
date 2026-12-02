"""Adapt the ATN web application and its bundled assets for Uvicorn."""
import os
import re
from urllib.parse import urlsplit

from django.conf import settings
from whitenoise import WhiteNoise

from olympia.wsgi import django_app
from services.wsgi.asgi import adapt_wsgi


static_and_web = WhiteNoise(
    django_app, root=settings.STATIC_ROOT,
    prefix=urlsplit(settings.STATIC_URL).path, max_age=settings.PUBLIC_ASSET_MAX_AGE)
mozilla_app = re.compile(r'^/[a-z]{2,3}(?:-[A-Z]{2,3})?/(?:firefox|android)/')


def web(environ, start_response):
    scope = environ['asgi.scope']
    redirect_to = None
    if (os.environ.get('ATN_CADDY_INGRESS') != '1' and
            environ.get('HTTP_X_FORWARDED_PROTO') == 'http'):
        redirect_to = settings.SITE_URL
        status = '301 Moved Permanently'
    elif mozilla_app.match(scope['path']):
        redirect_to = 'https://addons.mozilla.org'
        status = '302 Found'
    if redirect_to:
        target = redirect_to + scope['raw_path'].decode('ascii')
        if environ['QUERY_STRING']:
            target += '?' + environ['QUERY_STRING']
        start_response(status, [('Location', target), ('Content-Length', '0')])
        return []

    # WSGI requests carry their body length in CONTENT_LENGTH. h11 checks
    # the framing of that body before passing it to the application.
    if environ.get('HTTP_TRANSFER_ENCODING'):
        start_response('411 Length Required', [('Content-Length', '0')])
        return []
    if int(environ.get('CONTENT_LENGTH') or 0) > 100_000_000:
        start_response('413 Payload Too Large', [('Content-Length', '0')])
        return []
    return static_and_web(environ, start_response)


application = adapt_wsgi(web)
