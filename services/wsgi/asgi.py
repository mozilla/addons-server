import logging
import os
import threading

from a2wsgi import WSGIMiddleware

from services.wsgi.access_log import filtered_target


def filter_access_log(record):
    """Keep Uvicorn's HTTP access record, including known public query fields."""
    client, method, target, protocol, status = record.args
    record.args = (client, method, filtered_target(target), protocol, status)
    return True


def with_caddy_metadata(app):
    def application(environ, start_response):
        # Only enabled for the loopback-only WSGI listener. Caddy overwrites
        # the request ID before proxying and strips these private worker headers.
        environ['atn.request_id'] = environ.get('HTTP_X_AMO_REQUEST_ID')

        def start(status, headers, exc_info=None):
            headers = headers + [
                ('X-Atn-Worker-Pid', str(os.getpid())),
                ('X-Atn-Worker-Tid', str(threading.get_native_id())),
            ]
            return start_response(status, headers, exc_info)

        return app(environ, start)
    return application


def adapt_wsgi(app):
    # Both WSGI apps configure logging on import and disable existing loggers.
    logging.getLogger('uvicorn.error').disabled = False
    if os.environ.get('ATN_CADDY_INGRESS') == '1':
        app = with_caddy_metadata(app)
    else:
        access_log = logging.getLogger('uvicorn.access')
        access_log.addFilter(filter_access_log)
        access_log.disabled = False
    return WSGIMiddleware(app, workers=int(os.environ.get('WSGI_THREADS', 4)))
