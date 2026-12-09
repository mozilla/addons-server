from django.db import OperationalError, models

import MySQLdb as mysql
import pytest

from pyquery import PyQuery as pq

from olympia.addons.models import Addon
from olympia.amo.middleware import ReadOnlyMiddleware
from olympia.amo.tests import reverse_ns


@pytest.yield_fixture
def read_only_mode(client, settings, db):
    def _db_error(*args, **kwargs):
        raise mysql.OperationalError("You can't do this in read-only mode.")

    settings.SLAVE_DATABASES = ['default']
    models.signals.pre_save.connect(_db_error)
    models.signals.pre_delete.connect(_db_error)

    from olympia.lib.settings_base import read_only_mode

    env = {key: getattr(settings, key) for key in settings._explicit_settings}

    read_only_mode(env)

    for key, value in env.items():
        setattr(settings, key, value)

    client.handler.load_middleware()

    yield

    models.signals.pre_save.disconnect(_db_error)
    models.signals.pre_delete.disconnect(_db_error)


def test_db_error(read_only_mode):
    with pytest.raises(mysql.OperationalError):
        Addon.objects.create(id=12)


def test_bail_on_post(read_only_mode, client):
    response = client.post('/en-US/firefox/')
    assert response.status_code == 503
    title = pq(response.content)('title').text()
    assert title.startswith('Maintenance in progress'), title


@pytest.mark.parametrize('method', ('post', 'put', 'delete', 'patch'))
def test_api_bail_on_write_method(read_only_mode, client, method):
    response = getattr(client, method)(reverse_ns('abusereportuser-list'))

    assert response.status_code == 503
    assert 'website maintenance' in response.json()['error']


@pytest.mark.parametrize('method', ('get', 'head'))
@pytest.mark.parametrize('api_version', ('v3', 'v4', 'v4dev'))
@pytest.mark.parametrize('view', ('authenticate', 'login_start'))
def test_api_bail_on_fxa_flow(client, settings, method, api_version, view):
    settings.READ_ONLY = True
    url = reverse_ns('accounts.' + view, api_version=api_version)
    assert getattr(client, method)(url).status_code == 503


@pytest.mark.parametrize(
    'error_class', (OperationalError, mysql.OperationalError))
def test_read_only_api_database_error(rf, settings, error_class):
    settings.READ_ONLY = True
    request = rf.get(reverse_ns('addon-compat-override'))
    request.is_api = True
    middleware = ReadOnlyMiddleware()

    assert middleware.process_request(request) is None
    response = middleware.process_exception(
        request, error_class(1142, 'UPDATE command denied'))
    assert response.status_code == 503
    assert middleware.process_exception(
        request, error_class(1142, 'SELECT command denied')) is None
    for option in ('--read-only', '--super-read-only'):
        response = middleware.process_exception(
            request, error_class(1290, 'The server is running with the {} '
                                 'option'.format(option)))
        assert response.status_code == 503
    assert middleware.process_exception(
        request, error_class(1290, 'The server is using --secure-file-priv')
    ) is None
    assert middleware.process_exception(
        request, error_class(2013, 'Lost connection')) is None
