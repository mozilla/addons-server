from unittest import TestCase

import mock
import pytest

from olympia.accounts import verify


class TestProfile(TestCase):

    def setUp(self):
        patcher = mock.patch('olympia.accounts.verify.requests.get')
        self.get = patcher.start()
        self.addCleanup(patcher.stop)

    @mock.patch.object(verify.log.logger, 'disabled', False)
    def test_success(self):
        profile_data = {
            'uid': 'fxa-user-id', 'email': 'yo@oy.com',
            'twoFactorAuthentication': False, 'new_field': 'secret-new-value',
        }
        self.get.return_value.status_code = 200
        self.get.return_value.json.return_value = profile_data
        with self.assertLogs('accounts.verify', level='DEBUG') as logs:
            profile = verify.get_fxa_profile('profile-plz', {
                'profile_host': 'https://app.fxa/v1',
            })
        assert profile == profile_data
        messages = '\n'.join(logs.output)
        assert 'fxa-user-id' in messages
        assert 'yo@oy.com' in messages
        assert 'twoFactorAuthentication' in messages and 'False' in messages
        assert 'secret-new-value' not in messages
        assert 'profile-plz' not in messages
        self.get.assert_called_with('https://app.fxa/v1/profile', headers={
            'Authorization': 'Bearer profile-plz',
        }, timeout=(3, 10))

    def test_timeout(self):
        self.get.side_effect = verify.requests.exceptions.ReadTimeout('secret')
        with pytest.raises(verify.FxAResponseError) as error:
            verify.get_fxa_profile('profile-plz', {
                'profile_host': 'https://app.fxa/v1',
            })
        assert str(error.value) == 'Profile lookup timed out'

    def test_success_no_email(self):
        profile_data = {
            'uid': 'fxa-user-id', 'email': '',
            'twoFactorAuthentication': {'nested': 'secret-nested-value'},
        }
        self.get.return_value.status_code = 200
        self.get.return_value.json.return_value = profile_data
        with pytest.raises(verify.IdentificationError) as error:
            verify.get_fxa_profile('profile-plz', {
                'profile_host': 'https://app.fxa/v1',
            })
        assert 'fxa-user-id' in str(error.value)
        assert 'secret-nested-value' not in str(error.value)
        assert 'profile-plz' not in str(error.value)
        self.get.assert_called_with('https://app.fxa/v1/profile', headers={
            'Authorization': 'Bearer profile-plz',
        }, timeout=(3, 10))

    def test_failure(self):
        profile_data = {'errno': 'secret-invalid-errno',
                        'error': 'secret-text'}
        self.get.return_value.status_code = 400
        self.get.return_value.json.return_value = profile_data
        with pytest.raises(verify.IdentificationError) as error:
            verify.get_fxa_profile('profile-plz', {
                'profile_host': 'https://app.fxa/v1',
            })
        assert '400' in str(error.value)
        assert 'secret-' not in str(error.value)
        assert 'profile-plz' not in str(error.value)
        self.get.assert_called_with('https://app.fxa/v1/profile', headers={
            'Authorization': 'Bearer profile-plz',
        }, timeout=(3, 10))


class TestToken(TestCase):

    def setUp(self):
        patcher = mock.patch('olympia.accounts.verify.requests.post')
        self.post = patcher.start()
        self.addCleanup(patcher.stop)

    @mock.patch.object(verify.log.logger, 'disabled', False)
    def test_success(self):
        token_data = {
            'access_token': 'c0de', 'expires_in': 3600,
            'new_credential': 'secret-new-value',
        }
        self.post.return_value.status_code = 200
        self.post.return_value.json.return_value = token_data
        with self.assertLogs('accounts.verify', level='DEBUG') as logs:
            token = verify.get_fxa_token('token-plz', {
                'client_id': 'test-client-id',
                'client_secret': "don't look",
                'oauth_host': 'https://app.fxa/oauth/v1',
                'redirect_url': 'https://addons.test/fxa',
            })
        assert token == token_data
        messages = '\n'.join(logs.output)
        assert '3600' in messages
        for secret in ('c0de', 'token-plz', "don't look", 'secret-new-value'):
            assert secret not in messages
        self.post.assert_called_with('https://app.fxa/oauth/v1/token', data={
            'code': 'token-plz',
            'client_id': 'test-client-id',
            'client_secret': "don't look",
            'redirect_uri': 'https://addons.test/fxa',
        }, timeout=(3, 10))

    def test_connection_failure(self):
        self.post.side_effect = verify.requests.exceptions.ConnectionError('secret')
        with pytest.raises(verify.FxAResponseError) as error:
            verify.get_fxa_token('token-plz', {
                'client_id': 'test-client-id', 'client_secret': 'secret',
                'oauth_host': 'https://app.fxa/oauth/v1',
            })
        assert str(error.value) == 'Token exchange connection failed'

    def test_no_token(self):
        token_data = {'access_token': ''}
        self.post.return_value.status_code = 200
        self.post.return_value.json.return_value = token_data
        with pytest.raises(verify.IdentificationError):
            verify.get_fxa_token('token-plz', {
                'client_id': 'test-client-id',
                'client_secret': "don't look",
                'oauth_host': 'https://app.fxa/oauth/v1',
            })
        self.post.assert_called_with('https://app.fxa/oauth/v1/token', data={
            'code': 'token-plz',
            'client_id': 'test-client-id',
            'client_secret': "don't look",
        }, timeout=(3, 10))

    def test_failure(self):
        token_data = {'errno': 110, 'error': 'secret-provider-text'}
        self.post.return_value.status_code = 400
        self.post.return_value.json.return_value = token_data
        with pytest.raises(verify.IdentificationError) as error:
            verify.get_fxa_token('token-plz', {
                'client_id': 'test-client-id',
                'client_secret': "don't look",
                'oauth_host': 'https://app.fxa/oauth/v1',
            })
        assert '400' in str(error.value) and '110' in str(error.value)
        assert 'secret-provider-text' not in str(error.value)
        assert 'token-plz' not in str(error.value)
        self.post.assert_called_with('https://app.fxa/oauth/v1/token', data={
            'code': 'token-plz',
            'client_id': 'test-client-id',
            'client_secret': "don't look",
        }, timeout=(3, 10))


class TestIdentify(TestCase):

    CONFIG = {'foo': 'bar'}

    def setUp(self):
        patcher = mock.patch('olympia.accounts.verify.get_fxa_token')
        self.get_token = patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch('olympia.accounts.verify.get_fxa_profile')
        self.get_profile = patcher.start()
        self.addCleanup(patcher.stop)

    def test_token_raises(self):
        self.get_token.side_effect = verify.IdentificationError
        with pytest.raises(verify.IdentificationError):
            verify.fxa_identify('heya', self.CONFIG)
        self.get_token.assert_called_with('heya', self.CONFIG)
        assert not self.get_profile.called

    def test_profile_raises(self):
        self.get_token.return_value = {'access_token': 'bee5'}
        self.get_profile.side_effect = verify.IdentificationError
        with pytest.raises(verify.IdentificationError):
            verify.fxa_identify('heya', self.CONFIG)
        self.get_token.assert_called_with('heya', self.CONFIG)
        self.get_profile.assert_called_with('bee5', self.CONFIG)

    def test_all_good(self):
        self.get_token.return_value = {'access_token': 'cafe'}
        self.get_profile.return_value = {'email': 'me@em.hi'}
        identity = verify.fxa_identify('heya', self.CONFIG)
        assert identity == {'email': 'me@em.hi'}
        self.get_token.assert_called_with('heya', self.CONFIG)
        self.get_profile.assert_called_with('cafe', self.CONFIG)
