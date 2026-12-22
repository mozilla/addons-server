import json
import os
from datetime import timedelta

from django.conf import settings
from django.test.utils import override_settings
from django.urls import reverse

import time_machine

from olympia import amo
from olympia.addons.models import DeniedGuid
from olympia.amo.tests import (
    APITestClientJWT,
    APITestClientSessionID,
    TestCase,
    addon_factory,
    get_random_ip,
    reverse_ns,
    user_factory,
)

from ..models import FileUpload
from ..views import FileUploadViewSet
from .test_models import UploadMixin


files_fixtures = 'src/olympia/files/fixtures/files/'
unicode_filenames = 'src/olympia/files/fixtures/files/unicode-filenames.xpi'
not_binary = 'install.js'
binary = 'dictionaries/ar.dic'


class TestServeFileUpload(UploadMixin, TestCase):
    def setUp(self):
        super().setUp()

        self.upload = self.get_upload('webextension.xpi')
        self.url = reverse('files.serve_file_upload', args=[self.upload.uuid.hex])

    def test_returns_error_when_no_access_token(self):
        resp = self.client.get(self.url)

        assert resp.status_code == 403

    def test_returns_error_when_access_token_is_invalid(self):
        resp = self.client.get(f'{self.url}?access_token=nope')

        assert resp.status_code == 403

    def test_get(self):
        resp = self.client.get(self.upload.get_authenticated_download_url())

        assert resp.status_code == 200
        assert resp['content-type'] == 'application/octet-stream'
        assert resp[settings.XSENDFILE_HEADER] == self.upload.file_path

    def test_returns_410_when_upload_path_is_falsey(self):
        self.upload.path = ''
        self.upload.save()

        resp = self.client.get(self.upload.get_authenticated_download_url())

        assert resp.status_code == 410


class TestFileUploadViewSet(UploadMixin, TestCase):
    client_class = APITestClientSessionID
    expected_source = amo.UPLOAD_SOURCE_PINGUINO

    def setUp(self):
        super().setUp()
        self.list_url = reverse_ns('addon-upload-list', api_version='v5')
        self.user = user_factory(read_dev_agreement=self.days_ago(0))
        # Add a file upload
        self.upload = FileUpload.objects.create(
            user=self.user,
            source=self.expected_source,
            ip_address='127.0.0.9',
            channel=amo.CHANNEL_LISTED,
        )
        # Add some other ones from other users
        self.other_user_upload = FileUpload.objects.create(
            user=user_factory(),
            source=self.expected_source,
            ip_address='127.0.0.10',
            channel=amo.CHANNEL_LISTED,
        )
        FileUpload.objects.create(
            user=user_factory(),
            source=self.expected_source,
            ip_address='127.0.0.11',
            channel=amo.CHANNEL_LISTED,
        )

        self.detail_url = reverse_ns(
            'addon-upload-detail',
            kwargs={'uuid': self.upload.uuid.hex},
            api_version='v5',
        )
        self.client.login_api(self.user)

    def _xpi_filepath(self, guid, version):
        return os.path.join(
            'src',
            'olympia',
            'signing',
            'fixtures',
            f'{guid}-{version}.xpi',
        )

    def _create_post(self, channel_name='listed', ip='63.245.208.194'):
        with open(self._xpi_filepath('@upload-version', '3.0'), 'rb') as upload:
            data = {
                'upload': upload,
                'channel': channel_name,
            }

            response = self.client.post(
                self.list_url,
                data,
                format='multipart',
                REMOTE_ADDR=ip,
                HTTP_X_FORWARDED_FOR=f'{ip}, {get_random_ip()}',
            )
        return response

    def test_submissions_disabled(self):
        self.create_flag('enable-submissions', note=':-(', everyone=False)
        expected = {
            'error': 'Add-on uploads are temporarily unavailable.',
            'reason': ':-(',
        }
        response = self._create_post()
        assert response.status_code == 503
        assert response.json() == expected
        self.create_flag('enable-submissions', note=':-(', users=[self.user.id])
        response = self._create_post()
        assert response.status_code != 503

    def test_not_authenticated(self):
        self.client.logout_api()
        response = self.client.get(
            self.list_url,
        )
        assert response.status_code == 401

    def test_no_developer_agreement(self):
        self.user.update(read_dev_agreement=None)
        response = self._create_post()
        assert response.status_code in [401, 403]  # JWT auth is a 401; web auth is 403

    def _test_create(self, channel, channel_name):
        upload_count_before = FileUpload.objects.count()

        response = self._create_post(channel_name)
        assert response.status_code == 201

        assert FileUpload.objects.count() == upload_count_before + 1
        upload = FileUpload.objects.last()

        assert upload.name == f'{upload.uuid.hex}_@upload-version-3.0.xpi'
        assert upload.source == self.expected_source
        assert upload.user == self.user
        assert upload.version == '3.0'
        assert upload.ip_address == '63.245.208.194'
        assert upload.channel == channel

        data = response.json()
        assert data['uuid'] == upload.uuid.hex
        assert data['channel'] == channel_name

    def test_create_listed(self):
        self._test_create(amo.CHANNEL_LISTED, 'listed')

    def test_create_unlisted(self):
        self._test_create(amo.CHANNEL_UNLISTED, 'unlisted')

    def test_create_enterprise(self):
        self._test_create(amo.CHANNEL_ENTERPRISE, 'enterprise')

    def test_list(self):
        response = self.client.get(
            self.list_url,
        )
        data = response.json()['results']
        assert len(data) == 1  # only the users own uploads
        assert data[0]['uuid'] == self.upload.uuid.hex
        assert data[0]['url'] == self.detail_url

    def test_api_unavailable(self):
        with override_settings(DRF_API_GATES={'v5': []}):
            response = self.client.get(
                self.list_url,
            )
        assert response.status_code == 403

    def test_retrieve(self):
        response = self.client.get(self.detail_url)
        data = response.json()
        assert data['uuid'] == self.upload.uuid.hex
        assert data['url'] == self.detail_url

    def test_retrieve_manifest_data(self):
        assert self.client.get(self.detail_url).json()['manifest_data'] is None

        upload = self.get_upload('webextension.xpi', user=self.user)
        detail_url = reverse_ns(
            'addon-upload-detail', kwargs={'uuid': upload.uuid.hex}, api_version='v5'
        )
        assert self.client.get(detail_url).json()['manifest_data'] == {
            'name': 'My WebExtension Addon',
            'summary': 'just a test addon with the manifest.json format',
            'homepage': None,
            'type': 'extension',
            'explicitly_compatible_with_android': False,
        }

        upload.update(addon=addon_factory())
        assert self.client.get(detail_url).json()['manifest_data'] is None

    def test_retrieve_manifest_data_android(self):
        upload = self.get_upload('webextension_gecko_android.xpi', user=self.user)
        detail_url = reverse_ns(
            'addon-upload-detail', kwargs={'uuid': upload.uuid.hex}, api_version='v5'
        )
        data = self.client.get(detail_url).json()['manifest_data']
        assert data['explicitly_compatible_with_android'] is True

    def test_retrieve_manifest_data_type(self):
        upload = self.get_upload(
            abspath='src/olympia/devhub/tests/addons/static_theme.zip', user=self.user
        )
        detail_url = reverse_ns(
            'addon-upload-detail', kwargs={'uuid': upload.uuid.hex}, api_version='v5'
        )
        assert self.client.get(detail_url).json()['manifest_data']['type'] == (
            'statictheme'
        )

    def test_retrieve_manifest_data_translations(self):
        upload = self.get_upload('notify-link-clicks-i18n.xpi', user=self.user)
        detail_url = reverse_ns(
            'addon-upload-detail', kwargs={'uuid': upload.uuid.hex}, api_version='v5'
        )
        data = self.client.get(detail_url).json()['manifest_data']
        assert data['name']['en-US'] == 'Notify link clicks i18n'
        assert data['name']['de'] == 'Meine Beispielerweiterung'

    def _full_check(self, upload, **params):
        detail_url = reverse_ns(
            'addon-upload-detail', kwargs={'uuid': upload.uuid.hex}, api_version='v5'
        )
        return self.client.get(detail_url, {'full_check': 'true', **params})

    def test_full_check_is_opt_in(self):
        addon_factory(guid='@webextension-guid')
        upload = self.get_upload('webextension.xpi', user=self.user)
        detail_url = reverse_ns(
            'addon-upload-detail', kwargs={'uuid': upload.uuid.hex}, api_version='v5'
        )
        data = self.client.get(detail_url).json()
        assert data['valid'] is True
        assert data['validation']['messages'] == []

    def test_full_check_new_addon_valid(self):
        upload = self.get_upload('webextension.xpi', user=self.user)
        data = self._full_check(upload).json()
        assert data['valid'] is True
        assert data['validation']['errors'] == 0
        assert data['manifest_data']['name'] == 'My WebExtension Addon'

    def test_full_check_duplicate_addon_id(self):
        addon_factory(guid='@webextension-guid')
        upload = self.get_upload('webextension.xpi', user=self.user)
        data = self._full_check(upload).json()
        assert data['valid'] is False
        assert data['manifest_data'] is None
        assert data['validation']['errors'] == 1
        assert data['validation']['messages'] == [
            {
                'id': ['submission', 'duplicate_addon_id'],
                'type': 'error',
                'message': 'Duplicate add-on ID found.',
                'tier': 1,
            }
        ]

    def test_full_check_duplicate_addon_id_denied_guid(self):
        DeniedGuid.objects.create(guid='@webextension-guid')
        upload = self.get_upload('webextension.xpi', user=self.user)
        data = self._full_check(upload).json()
        assert data['valid'] is False
        assert data['validation']['messages'][0]['id'] == [
            'submission',
            'duplicate_addon_id',
        ]
        assert 'addon' not in data['validation']['messages'][0]

    def test_full_check_duplicate_addon_id_own_addon(self):
        addon = addon_factory(guid='@webextension-guid', users=[self.user])
        upload = self.get_upload('webextension.xpi', user=self.user)
        [message] = self._full_check(upload).json()['validation']['messages']
        assert message['message'] == 'This add-on ID is already used by your add-on.'
        assert message['addon'] == {
            'id': addon.id,
            'slug': addon.slug,
            'name': str(addon.name),
        }

    def test_full_check_duplicate_addon_id_own_deleted_addon(self):
        addon_factory(
            guid='@webextension-guid', users=[self.user], status=amo.STATUS_DELETED
        )
        upload = self.get_upload('webextension.xpi', user=self.user)
        [message] = self._full_check(upload).json()['validation']['messages']
        assert message['message'] == 'Duplicate add-on ID found.'
        assert 'addon' not in message

    def test_full_check_duplicate_addon_id_own_disabled_addon(self):
        addon_factory(
            guid='@webextension-guid', users=[self.user], status=amo.STATUS_DISABLED
        )
        upload = self.get_upload('webextension.xpi', user=self.user)
        [message] = self._full_check(upload).json()['validation']['messages']
        assert message['message'] == 'Duplicate add-on ID found.'
        assert 'addon' not in message

    def test_full_check_skipped_when_linter_failed(self):
        addon_factory(guid='@webextension-guid')
        validation = json.dumps(
            {
                'errors': 1,
                'warnings': 0,
                'notices': 0,
                'metadata': {},
                'messages': [{'type': 'error', 'message': 'Linter error'}],
            }
        )
        upload = self.get_upload(
            'webextension.xpi', user=self.user, validation=validation
        )
        data = self._full_check(upload).json()
        assert data['valid'] is False
        assert data['validation']['messages'] == [
            {'type': 'error', 'message': 'Linter error'}
        ]

    def test_full_check_other_errors(self):
        upload = self.get_upload(
            abspath='src/olympia/devhub/tests/addons/static_theme.zip', user=self.user
        )
        with override_settings(MAX_STATICTHEME_SIZE=1):
            data = self._full_check(upload).json()
        assert data['valid'] is False
        [message] = data['validation']['messages']
        assert message['id'] == ['submission', 'invalid']
        assert message['message'].startswith('Maximum size for WebExtension themes')

    def test_full_check_version(self):
        addon = addon_factory(
            guid='@webextension-guid',
            users=[self.user],
            version_kw={'version': '0.0.0.1'},
        )
        upload = self.get_upload('webextension.xpi', user=self.user)
        data = self._full_check(upload, addon=addon.slug).json()
        assert data['valid'] is True
        assert data['validation']['messages'] == []

        data = self._full_check(upload, addon=addon.id).json()
        assert data['valid'] is True

    def test_full_check_version_guid_mismatch(self):
        addon = addon_factory(guid='@other-guid', users=[self.user])
        upload = self.get_upload('webextension.xpi', user=self.user)
        data = self._full_check(upload, addon=addon.slug).json()
        assert data['valid'] is False
        [message] = data['validation']['messages']
        assert message['id'] == ['submission', 'invalid']
        assert 'does not match the ID of your add-on' in message['message']

    def test_full_check_version_exists(self):
        addon = addon_factory(
            guid='@webextension-guid',
            users=[self.user],
            version_kw={'version': '0.0.1'},
        )
        upload = self.get_upload('webextension.xpi', user=self.user)
        data = self._full_check(upload, addon=addon.slug).json()
        assert data['valid'] is False
        [message] = data['validation']['messages']
        assert message['id'] == ['submission', 'version_exists']
        assert message['message'] == 'Version 0.0.1 already exists.'

    def test_full_check_version_not_greater_than_listed(self):
        addon = addon_factory(
            guid='@webextension-guid',
            users=[self.user],
            version_kw={'version': '1.0'},
            file_kw={'is_signed': True},
        )
        upload = self.get_upload('webextension.xpi', user=self.user)
        data = self._full_check(upload, addon=addon.slug).json()
        assert data['valid'] is False
        [message] = data['validation']['messages']
        assert message['id'] == ['submission', 'version_not_greater']

        upload = self.get_upload(
            'webextension.xpi', user=self.user, channel=amo.CHANNEL_UNLISTED
        )
        assert self._full_check(upload, addon=addon.slug).json()['valid'] is True

    def test_full_check_listed_not_allowed(self):
        addon = addon_factory(
            guid='@webextension-guid',
            users=[self.user],
            version_kw={'version': '0.0.0.1'},
            disabled_by_user=True,
        )
        upload = self.get_upload('webextension.xpi', user=self.user)
        data = self._full_check(upload, addon=addon.slug).json()
        assert data['valid'] is False
        [message] = data['validation']['messages']
        assert message['id'] == ['submission', 'listed_not_allowed']
        assert message['message'] == (
            'Listed versions cannot be submitted while add-on is disabled.'
        )

        addon.update(disabled_by_user=False, status=amo.STATUS_REJECTED)
        [message] = self._full_check(upload, addon=addon.slug).json()['validation'][
            'messages'
        ]
        assert message['id'] == ['submission', 'listed_not_allowed']

        upload = self.get_upload(
            'webextension.xpi', user=self.user, channel=amo.CHANNEL_UNLISTED
        )
        assert self._full_check(upload, addon=addon.slug).json()['valid'] is True

    def test_full_check_addon_not_author(self):
        addon = addon_factory(guid='@webextension-guid')
        upload = self.get_upload('webextension.xpi', user=self.user)
        assert self._full_check(upload, addon=addon.slug).status_code == 404
        assert self._full_check(upload, addon='does-not-exist').status_code == 404

    def test_full_check_addon_disabled_by_mozilla(self):
        addon = addon_factory(
            guid='@webextension-guid', users=[self.user], status=amo.STATUS_DISABLED
        )
        upload = self.get_upload('webextension.xpi', user=self.user)
        assert self._full_check(upload, addon=addon.slug).status_code == 403

    def test_addon_param_ignored_without_full_check(self):
        addon = addon_factory(guid='@webextension-guid')
        upload = self.get_upload('webextension.xpi', user=self.user)
        detail_url = reverse_ns(
            'addon-upload-detail', kwargs={'uuid': upload.uuid.hex}, api_version='v5'
        )
        response = self.client.get(detail_url, {'addon': addon.slug})
        assert response.status_code == 200
        assert response.json()['valid'] is True

    def test_cannot_retrieve_other_uploads(self):
        detail_url = reverse_ns(
            'addon-upload-detail',
            kwargs={'uuid': self.other_user_upload.uuid.hex},
            api_version='v5',
        )
        response = self.client.get(
            detail_url,
        )
        assert response.status_code == 404

    def test_throttling_ip_burst(self):
        ip = '63.245.208.194'
        with time_machine.travel('2019-04-08 15:16:23.42', tick=False) as frozen_time:
            for _ in range(6):
                self._add_fake_throttling_action(
                    view_class=FileUploadViewSet,
                    url=self.list_url,
                    user=user_factory(),
                    remote_addr=ip,
                )

            # At this point we should be throttled since we're using the same
            # IP. (we're still inside the frozen time context).
            response = self._create_post(ip=ip)
            assert response.status_code == 429, response.content

            # 'Burst' throttling is 1 minute, so 61 seconds later we should be
            # allowed again.
            frozen_time.shift(delta=timedelta(seconds=61))
            response = self._create_post(ip=ip)
            assert response.status_code == 201, response.content

    def test_throttling_ip_hourly(self):
        ip = '63.245.208.194'
        with time_machine.travel('2019-04-08 15:16:23.42', tick=False) as frozen_time:
            for _ in range(50):
                self._add_fake_throttling_action(
                    view_class=FileUploadViewSet,
                    url=self.list_url,
                    user=user_factory(),
                    remote_addr=ip,
                )

            # At this point we should be throttled since we're using the same
            # IP. (we're still inside the frozen time context).
            response = self._create_post(ip=ip)
            assert response.status_code == 429, response.content

            # One minute later, past the 'burst' throttling period, we're still
            # blocked by the 'hourly' limit.
            frozen_time.shift(delta=timedelta(seconds=61))
            response = self._create_post(ip=ip)
            assert response.status_code == 429

            # 'hourly' throttling is 1 hour, so 3601 seconds later we should
            # be allowed again.
            frozen_time.shift(delta=timedelta(seconds=3601))
            response = self._create_post(ip=ip)
            assert response.status_code == 201

    def test_throttling_user_burst(self):
        with time_machine.travel('2019-04-08 15:16:23.42', tick=False) as frozen_time:
            for _ in range(6):
                self._add_fake_throttling_action(
                    view_class=FileUploadViewSet,
                    url=self.list_url,
                    user=self.user,
                    remote_addr=get_random_ip(),
                )

            # At this point we should be throttled since we're using the same
            # user. (we're still inside the frozen time context).
            response = self._create_post(ip=get_random_ip())
            assert response.status_code == 429, response.content

            # 'Burst' throttling is 1 minute, so 61 seconds later we should be
            # allowed again.
            frozen_time.shift(delta=timedelta(seconds=61))
            response = self._create_post(ip=get_random_ip())
            assert response.status_code == 201, response.content

    def test_throttling_user_hourly(self):
        with time_machine.travel('2019-04-08 15:16:23.42', tick=False) as frozen_time:
            for _ in range(20):
                self._add_fake_throttling_action(
                    view_class=FileUploadViewSet,
                    url=self.list_url,
                    user=self.user,
                    remote_addr=get_random_ip(),
                )

            # At this point we should be throttled since we're using the same
            # user. (we're still inside the frozen time context).
            response = self._create_post(ip=get_random_ip())
            assert response.status_code == 429, response.content

            # One minute later, past the 'burst' throttling period, we're still
            # blocked by the 'hourly' limit.
            frozen_time.shift(delta=timedelta(seconds=61))
            response = self._create_post(ip=get_random_ip())
            assert response.status_code == 429, response.content

            # 3601 seconds later we should be allowed again.
            frozen_time.shift(delta=timedelta(seconds=3601))
            response = self._create_post(ip=get_random_ip())
            assert response.status_code == 201, response.content

    def test_throttling_user_daily(self):
        with time_machine.travel('2019-04-08 15:16:23.42', tick=False) as frozen_time:
            for _ in range(48):
                self._add_fake_throttling_action(
                    view_class=FileUploadViewSet,
                    url=self.list_url,
                    user=self.user,
                    remote_addr=get_random_ip(),
                )

            # At this point we should be throttled since we're using the same
            # user. (we're still inside the frozen time context).
            response = self._create_post(ip=get_random_ip())
            assert response.status_code == 429, response.content

            # One minute later, past the 'burst' throttling period, we're still
            # blocked by the 'hourly' limit.
            frozen_time.shift(delta=timedelta(seconds=61))
            response = self._create_post(ip=get_random_ip())
            assert response.status_code == 429, response.content

            # After the hourly limit, still blocked.
            frozen_time.shift(delta=timedelta(seconds=3601))
            response = self._create_post(ip=get_random_ip())
            assert response.status_code == 429, response.content

            # 86401 seconds later we should be allowed again (24h + 1s).
            frozen_time.shift(delta=timedelta(seconds=86401))
            response = self._create_post(ip=get_random_ip())
            assert response.status_code == 201, response.content

    def test_invalid_content_type(self):
        # Invalid content type is just silently ignored, and therefore the
        # error becomes just a generic error about not being able to find the
        # data since we submitted nothing.
        response = self.client.post(self.list_url, content_type='lol', data='')
        assert response.status_code == 400
        assert response.json() == ['Missing "upload" key in multipart file data.']

    def test_invalid_multipart(self):
        response = self.client.post(
            self.list_url,
            content_type='multipart/form-data',
            data='something wicked',
        )
        assert response.status_code == 400


class TestFileUploadViewSetJWTAuth(TestFileUploadViewSet):
    client_class = APITestClientJWT
    expected_source = amo.UPLOAD_SOURCE_ADDON_API
