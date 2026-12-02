import requests

from django_statsd.clients import statsd

import olympia.core.logger


log = olympia.core.logger.getLogger('accounts.verify')
IdentificationError = LookupError


class FxAResponseError(IdentificationError):
    """An FxA failure whose diagnostic is safe to log at the callback."""


def _fxa_request(operation, send, url, **kwargs):
    try:
        # Requests measures connection time and time between response bytes.
        return send(url, timeout=(3, 10), **kwargs)
    except requests.exceptions.Timeout:
        raise FxAResponseError('{} timed out'.format(operation)) from None
    except requests.exceptions.ConnectionError:
        # Requests also reports a read timeout while consuming the body here.
        raise FxAResponseError('{} connection failed'.format(operation)) from None


def _log_fields(data, **allowed_types):
    if not isinstance(data, dict):
        return {}
    return {name: data[name] for name, field_type in allowed_types.items()
            if type(data.get(name)) is field_type}


def _http_error(operation, response):
    try:
        body = response.json()
    except ValueError:
        body = None
    return FxAResponseError('{} failed (HTTP {}) {}'.format(
        operation, response.status_code, _log_fields(body, errno=int)))


def fxa_identify(code, config=None):
    """Get an FxA profile for an access token. If identification fails an
    IdentificationError is raised."""
    try:
        with statsd.timer('accounts.fxa.identify.all'):
            token = get_fxa_token(code, config)['access_token']
            profile = get_fxa_profile(token, config)
    except Exception:
        statsd.incr('accounts.fxa.identify.all.fail')
        raise
    else:
        statsd.incr('accounts.fxa.identify.all.success')
        return profile


def get_fxa_token(code, config):
    log.debug('Getting token')
    payload = {
        'code': code,
        'client_id': config['client_id'],
        'client_secret': config['client_secret'],
    }
    if config.get('redirect_url'):
        payload['redirect_uri'] = config['redirect_url']
    with statsd.timer('accounts.fxa.identify.token'):
        response = _fxa_request('Token exchange', requests.post,
                                config['oauth_host'] + '/token', data=payload)
    if response.status_code != 200:
        raise _http_error('Token exchange', response)
    data = response.json()
    details = _log_fields(data, expires_in=int, errno=int)
    if not data.get('access_token'):
        raise FxAResponseError(
            'Token exchange returned no access token (HTTP 200) {}'.format(
                details))
    log.debug('Got token (HTTP 200) {}'.format(details))
    return data


def get_fxa_profile(token, config):
    log.debug('Getting profile')
    with statsd.timer('accounts.fxa.identify.profile'):
        response = _fxa_request(
            'Profile lookup', requests.get, config['profile_host'] + '/profile',
            headers={'Authorization': 'Bearer {token}'.format(token=token)})
    if response.status_code != 200:
        raise _http_error('Profile lookup', response)
    profile = response.json()
    details = _log_fields(profile, uid=str, email=str,
                          twoFactorAuthentication=bool)
    if not profile.get('email'):
        raise FxAResponseError('Profile missing email (HTTP 200) {}'.format(
            details))
    log.debug('Got profile (HTTP 200) {}'.format(details))
    return profile
