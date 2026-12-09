"""ATN request-target filtering and Caddy JSON access logging."""
import json
import os
import re
import signal
import subprocess
import sys
from urllib.parse import parse_qsl, quote, unquote, urlencode


SEARCH_FIELDS = {'q', 'tag', 'cat', 'appver', 'atype', 'platform', 'sort',
                 'page', 'page_size', 'type', 'app', 'lang'}
VERSIONCHECK_FIELDS = {'reqVersion', 'id', 'version', 'appID', 'appVersion',
                       'currentAppVersion', 'appOS', 'appABI', 'maxAppVersion',
                       'compatMode', 'locale', 'status', 'updateType'}
SEARCH_PATH = re.compile(r'/(?:search|autocomplete|recommendations|tag)(?:/|$)')
ALB_TRACE_ROOT = re.compile(r'(?:^|;)Root=(1-[0-9a-f]{8}-[0-9a-f]{24})(?:;|$)')


def filtered_target(target):
    path, _, query = target.partition('?')
    # Caddy records the original wire URI, which may contain escaped slashes.
    decoded_path = unquote(path)
    prefix, unsubscribe, _ = decoded_path.partition('/users/unsubscribe/')
    if unsubscribe:
        return quote(prefix + unsubscribe) + '[redacted]'
    if not query:
        return path

    fields = ()
    if decoded_path.endswith('/VersionCheck.php'):
        fields = VERSIONCHECK_FIELDS
    elif SEARCH_PATH.search(decoded_path):
        fields = SEARCH_FIELDS
    elif decoded_path.startswith('/user-media/addons/'):
        fields = {'filehash'}
    params = parse_qsl(query, keep_blank_values=True)
    query = urlencode([(key, value) for key, value in params if key in fields])
    return path + '?' + query if query else path


def error_category(message):
    # Proxy errors can quote an upstream URL or a private filesystem path.
    value = message.lower()
    for fragment, category in (
            ('timeout', 'timeout'), ('deadline exceeded', 'timeout'),
            ('connection refused', 'connection_refused'),
            ('reset by peer', 'connection_reset'),
            ('context canceled', 'canceled'), ('broken pipe', 'broken_pipe'),
            ('eof', 'end_of_stream')):
        if fragment in value:
            return category
    return 'error'


def first_header(headers, name):
    # Caddy can record a header with an empty value list (e.g. on redirects).
    return next(iter(headers.get(name) or ()), None)


def access_record(entry, service):
    """Select individual fields so raw URLs and header maps never reach ECS logs."""
    req = entry['request']
    req_headers = req.get('headers', {})
    resp_headers = entry.get('resp_headers', {})
    disposition = (first_header(resp_headers, 'Content-Disposition') or '').split(';', 1)[0]
    upstream = entry.get('upstream_status')
    status = entry.get('status', 0)
    handler = entry.get('handler')
    if not handler:
        if upstream:
            handler = 'application'
        elif 300 <= status < 400:
            handler = 'redirect'
        else:
            handler = 'proxy'
    error = entry.get('transfer_error') or entry.get('write_error') or entry.get('error')
    if entry.get('logger', '').startswith('http.log.error'):
        error = entry.get('msg')
    outcome = error_category(error) if error else 'completed'
    length = first_header(resp_headers, 'Content-Length')
    if (entry.get('msg') == 'aborting with incomplete response' or
            (not error and req.get('method') == 'GET' and status in (200, 206)
             and length and length.isdecimal() and 'size' in entry
             and entry['size'] < int(length))):
        outcome = 'incomplete_response'
    trusted = entry.get('trusted_proxy')
    scheme = 'https' if 'tls' in req else 'http'
    trace = None
    if trusted:
        forwarded = first_header(req_headers, 'X-Forwarded-Proto')
        if forwarded in ('http', 'https'):
            scheme = forwarded
        trace = ALB_TRACE_ROOT.search(first_header(req_headers, 'X-Amzn-Trace-Id') or '')
    record = {
        'ts': entry.get('ts'),
        'level': entry.get('level'),
        'logger': entry.get('logger'),
        'service': service,
        'request_id': first_header(resp_headers, 'X-Amo-Request-Id'),
        'alb_trace_root': trace.group(1) if trace else None,
        'client_ip': req.get('client_ip') or req.get('remote_ip'),
        'scheme': scheme,
        'host': req.get('host'),
        'method': req.get('method'),
        'target': filtered_target(req.get('uri', '')),
        'protocol': req.get('proto'),
        'user_agent': first_header(req_headers, 'User-Agent'),
        'status': entry.get('status'),
        'duration_ms': round(entry['duration'] * 1000, 3) if 'duration' in entry else None,
        'request_body_bytes': entry.get('bytes_read'),
        'response_body_bytes': entry.get('size'),
        'upstream_status': upstream,
        'upstream_header_ms': entry.get('upstream_header_ms'),
        'worker_pid': entry.get('worker_pid'),
        'worker_tid': entry.get('worker_tid'),
        'handler': handler,
        'outcome': outcome,
        'content_type': first_header(resp_headers, 'Content-Type'),
        'content_length': length,
        'content_disposition': disposition or None,
        'content_range': first_header(resp_headers, 'Content-Range'),
    }
    return {key: value for key, value in record.items() if value is not None}


def run_caddy():
    service = os.environ.get('ATN_SERVICE', 'web')
    # Keep Caddy's raw JSON on an anonymous pipe and drain it on shutdown.
    child = subprocess.Popen(
        ['caddy', 'run', '--config', 'docker/Caddyfile'],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda number, frame: child.send_signal(number))
    with child:
        for line in child.stdout:
            try:
                entry = json.loads(line)
            except (ValueError, UnicodeDecodeError):
                # Caddy may use plain text if it rejects its config at startup.
                if line.startswith((b'Error: adapting config', b'Error: loading initial config')):
                    print(line.decode('utf-8', 'replace').rstrip(), flush=True)
                else:
                    print('Caddy emitted a non-JSON diagnostic', flush=True)
                continue
            if 'request' in entry:
                entry = access_record(entry, service)
            elif entry.get('logger', '').startswith(('http.handlers.', 'http.log.', 'http.stdlib')):
                # A handler diagnostic outside a request record can carry a file path.
                entry = {key: entry[key] for key in ('ts', 'level', 'logger') if key in entry}
            print(json.dumps(entry, separators=(',', ':')), flush=True)
    return child.returncode


if __name__ == '__main__':
    sys.exit(run_caddy())
