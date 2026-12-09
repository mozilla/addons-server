import json
import logging
import os
import threading

import pytest

from services.wsgi.access_log import access_record
from services.wsgi.asgi import filter_access_log, with_caddy_metadata


@pytest.mark.parametrize('target, expected', [
    ('/thunderbird/search/?q=test&sort=popular&token=private',
     '/thunderbird/search/?q=test&sort=popular'),
    ('/update/VersionCheck.php?id=example&appVersion=115&unknown=private',
     '/update/VersionCheck.php?id=example&appVersion=115'),
    ('/user-media/addons/1/file.xpi?filehash=sha256%3Aabc&token=private',
     '/user-media/addons/1/file.xpi?filehash=sha256%3Aabc'),
    ('/api/v3/accounts/authenticate/?code=private&state=private',
     '/api/v3/accounts/authenticate/'),
    ('/en-US/thunderbird/users/unsubscribe/private/private/notice',
     '/en-US/thunderbird/users/unsubscribe/[redacted]'),
])
def test_access_log_fields(target, expected):
    record = logging.LogRecord('uvicorn.access', logging.INFO, '', 0, '',
                               ('client', 'GET', target, '1.1', 200), None)
    assert filter_access_log(record)
    assert record.args == ('client', 'GET', expected, '1.1', 200)


def test_caddy_access_log_selects_safe_fields():
    entry = {
        'request': {
            'uri': '/update/VersionCheck.php?id=addon&token=private',
            'method': 'GET', 'client_ip': '192.0.2.1',
            'headers': {
                'Referer': ['/accounts/?code=private'],
                'Authorization': ['Bearer private'],
                'X-Forwarded-Proto': ['https'],
                'X-Amzn-Trace-Id': ['Root=1-abcdef24-0123456789abcdef01234567;Parent=private'],
            },
        },
        'trusted_proxy': True, 'size': 42, 'duration': 0.02,
        'status': 200, 'upstream_status': 200, 'upstream_header_ms': 3,
        'handler': 'efs', 'worker_pid': '14', 'worker_tid': '18',
        'resp_headers': {
            'X-Amo-Request-Id': ['same-id'], 'X-Accel-Redirect': ['/private/file'],
            'Set-Cookie': ['sid=private'], 'Location': ['/private'],
            'Content-Disposition': ['attachment; filename=private'],
            'Content-Type': [], 'Content-Length': ['64'],
        },
    }
    out = access_record(entry, 'versioncheck')
    assert 'private' not in json.dumps(out)
    assert out['target'] == '/update/VersionCheck.php?id=addon'
    assert out['request_id'] == 'same-id'
    assert (out['worker_pid'], out['worker_tid']) == ('14', '18')
    assert (out['scheme'], out['client_ip']) == ('https', '192.0.2.1')
    assert out['alb_trace_root'] == '1-abcdef24-0123456789abcdef01234567'
    assert out['outcome'] == 'incomplete_response'
    assert (out['upstream_header_ms'], out['duration_ms']) == (3, 20)
    assert out['content_disposition'] == 'attachment'

    entry['request']['method'] = 'HEAD'
    assert access_record(entry, 'versioncheck')['outcome'] == 'completed'
    entry['request']['method'] = 'GET'
    entry['status'] = 304
    assert access_record(entry, 'versioncheck')['outcome'] == 'completed'


def test_caddy_failure_keeps_filtered_url_and_error_category():
    entry = {
        'request': {
            'uri': '/thunderbird/search/?q=needle&token=private',
            'headers': {'X-Forwarded-Proto': ['https'], 'X-Amzn-Trace-Id': ['private']},
        },
        'status': 502, 'transfer_error': 'connection refused proxying /private',
    }
    out = access_record(entry, 'search')
    assert 'private' not in json.dumps(out)
    assert out['target'] == '/thunderbird/search/?q=needle'
    assert out['outcome'] == 'connection_refused'
    assert out['handler'] == 'proxy'
    assert out['scheme'] == 'http'


def test_wsgi_worker_supplies_its_identity_to_caddy():
    def app(environ, start_response):
        assert environ['atn.request_id'] == 'from-ingress'
        start_response('200 OK', [('Content-Type', 'text/plain')])
        return [b'OK']

    headers = {}
    response = with_caddy_metadata(app)(
        {'HTTP_X_AMO_REQUEST_ID': 'from-ingress'},
        lambda status, values, exc_info=None: headers.update(values))
    assert response == [b'OK']
    assert headers['X-Atn-Worker-Pid'] == str(os.getpid())
    assert headers['X-Atn-Worker-Tid'] == str(threading.get_native_id())
