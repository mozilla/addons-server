from datetime import datetime, timedelta
from io import StringIO
from unittest import mock

from django.core.management import call_command

from olympia import amo
from olympia.activity.models import ActivityLog
from olympia.amo.tests import (
    TestCase,
    addon_factory,
    user_factory,
    version_factory,
)
from olympia.constants.scanners import (
    WEBHOOK,
    WEBHOOK_DURING_VALIDATION,
    WEBHOOK_ON_SOURCE_CODE_UPLOADED,
    WEBHOOK_ON_VERSION_SCANNED,
)
from olympia.reviewers.models import AutoApprovalSummary
from olympia.scanners.management.commands.retry_versions_waiting_on_scanners import (
    MIN_AGE,
)
from olympia.scanners.models import (
    ScannerResult,
    ScannerWebhook,
    ScannerWebhookEvent,
)


class TestBackfillSourceBuilderResults(TestCase):
    COMMAND = 'backfill_source_builder_results'

    def setUp(self):
        super().setUp()
        self.webhook = ScannerWebhook.objects.create(
            name='source-builder',
            url='https://example.org/',
            api_key='some-api-key',
            is_active=True,
        )
        self.webhook_event = ScannerWebhookEvent.objects.create(
            webhook=self.webhook, event=WEBHOOK_ON_SOURCE_CODE_UPLOADED
        )

    def _make_stuck_result(
        self,
        *,
        results=None,
        webhook_event=None,
        with_version=True,
        with_activity_log=True,
    ):
        if results is None:
            results = {'message': 'Task created'}

        version = None
        if with_version:
            addon = addon_factory()
            version = version_factory(addon=addon)

        activity_log = None
        if with_activity_log:
            activity_log = ActivityLog.objects.create(
                amo.LOG.SOURCE_CODE_UPLOADED,
                version.addon if version else addon_factory(),
                user=user_factory(),
            )

        return ScannerResult.objects.create(
            scanner=WEBHOOK,
            webhook_event=webhook_event or self.webhook_event,
            version=version,
            activity_log=activity_log,
            results=results,
        )

    def _run(self, *args):
        stdout = StringIO()
        call_command(self.COMMAND, *args, stdout=stdout)
        return stdout.getvalue()

    @mock.patch(
        'olympia.scanners.management.commands.'
        'backfill_source_builder_results._call_webhook'
    )
    def test_no_matching_results(self, _call_webhook_mock):
        output = self._run()

        assert 'Found 0 ScannerResult(s) to replay' in output
        assert not _call_webhook_mock.called

    @mock.patch(
        'olympia.scanners.management.commands.'
        'backfill_source_builder_results._call_webhook'
    )
    def test_lists_without_force(self, _call_webhook_mock):
        sr = self._make_stuck_result()

        output = self._run()

        assert 'Found 1 ScannerResult(s) to replay (force=False)' in output
        assert f'ScannerResult pk={sr.pk}' in output
        assert not _call_webhook_mock.called
        # Existing row is left untouched.
        sr.reload()
        assert sr.results == {'message': 'Task created'}

    @mock.patch(
        'olympia.scanners.management.commands.'
        'backfill_source_builder_results._call_webhook'
    )
    def test_force_calls_webhook_and_updates_existing_row(self, _call_webhook_mock):
        returned_data = {'message': 'done', 'something': 'else'}
        _call_webhook_mock.return_value = returned_data
        sr = self._make_stuck_result()

        self._run('--force')

        assert _call_webhook_mock.call_count == 1
        kwargs = _call_webhook_mock.call_args.kwargs
        assert kwargs['webhook'] == self.webhook

        payload = kwargs['payload']
        assert payload['event'] == 'on_source_code_uploaded'
        assert payload['activity_log_id'] == sr.activity_log.pk
        # The existing ScannerResult pk is reused so the service PATCHes back
        # onto the same row.
        assert payload['scanner_result_url'] == (
            f'http://testserver/api/v5/scanner/results/{sr.pk}/'
        )
        assert payload['version']['id'] == sr.version.pk
        assert payload['addon']['id'] == sr.version.addon.pk

        # No new ScannerResult was created — the existing row is reused.
        assert ScannerResult.objects.count() == 1
        sr.reload()
        assert sr.results == returned_data

    @mock.patch(
        'olympia.scanners.management.commands.'
        'backfill_source_builder_results._call_webhook'
    )
    def test_force_replays_results_with_empty_build_info(self, _call_webhook_mock):
        _call_webhook_mock.return_value = {'message': 'Task created'}
        sr = self._make_stuck_result(
            results={
                'version': '1.12.0',
                'buildInfo': {
                    'error': None,
                    'conclusion': None,
                    'buildScript': None,
                    'workflowUrl': None,
                },
                'annotations': {},
                'matchedRules': [],
            }
        )

        self._run('--force')

        assert _call_webhook_mock.call_count == 1
        sr.reload()
        assert sr.results == {'message': 'Task created'}

    @mock.patch(
        'olympia.scanners.management.commands.'
        'backfill_source_builder_results._call_webhook'
    )
    def test_ignores_non_matching_rows(self, _call_webhook_mock):
        # Different message.
        self._make_stuck_result(results={'message': 'something else'})
        # Build that ran.
        self._make_stuck_result(
            results={
                'version': '1.12.0',
                'buildInfo': {
                    'error': None,
                    'conclusion': 'success',
                    'buildScript': 'build.sh',
                    'workflowUrl': 'https://example.org/run/1',
                },
                'annotations': {},
                'matchedRules': [],
            }
        )
        # Different event.
        other_event = ScannerWebhookEvent.objects.create(
            webhook=self.webhook, event=WEBHOOK_DURING_VALIDATION
        )
        self._make_stuck_result(webhook_event=other_event)

        self._run('--force')

        assert not _call_webhook_mock.called

    @mock.patch(
        'olympia.scanners.management.commands.'
        'backfill_source_builder_results._call_webhook'
    )
    def test_skips_rows_missing_relations(self, _call_webhook_mock):
        sr_no_version = self._make_stuck_result(with_version=False)
        sr_no_activity = self._make_stuck_result(with_activity_log=False)

        output = self._run('--force')

        assert f'skip ScannerResult pk={sr_no_version.pk}' in output
        assert f'skip ScannerResult pk={sr_no_activity.pk}' in output
        assert not _call_webhook_mock.called

    @mock.patch(
        'olympia.scanners.management.commands.'
        'backfill_source_builder_results._call_webhook'
    )
    def test_continues_on_webhook_exception(self, _call_webhook_mock):
        _call_webhook_mock.side_effect = [
            RuntimeError('boom'),
            {'message': 'done'},
        ]
        sr1 = self._make_stuck_result()
        sr2 = self._make_stuck_result()

        self._run('--force')

        assert _call_webhook_mock.call_count == 2
        sr1.reload()
        sr2.reload()
        # First one wasn't updated because the call raised.
        assert sr1.results == {'message': 'Task created'}
        assert sr2.results == {'message': 'done'}


@mock.patch('olympia.scanners.tasks.wait_for_scanner_results.delay')
class TestRetryVersionsWaitingOnScanners(TestCase):
    COMMAND = 'retry_versions_waiting_on_scanners'

    def _create_waiting_version(self, *, created=None, **summary_kwargs):
        version = version_factory(
            addon=addon_factory(), file_kw={'status': amo.STATUS_AWAITING_REVIEW}
        )
        version.update(created=created or self.days_ago(3))
        summary_kwargs.setdefault('is_waiting_on_scanners', True)
        AutoApprovalSummary.objects.create(version=version, **summary_kwargs)
        return version

    def _run(self, *args):
        stdout = StringIO()
        call_command(self.COMMAND, *args, stdout=stdout)
        return stdout.getvalue()

    def test_min_age(self, delay_mock):
        # 2h countdown, then a retry every 2h, 12 times, for each of the two
        # steps we wait in.
        assert MIN_AGE == timedelta(hours=52)

    def test_nothing_to_do(self, delay_mock):
        output = self._run('--force')

        assert 'Found 0 version(s) waiting on scanners (force=True).' in output
        assert not delay_mock.called

    def test_schedules_the_task(self, delay_mock):
        version = self._create_waiting_version()

        output = self._run('--force')

        # No scanner owes us any of the results `on_version_scanned`
        # aggregates, so the version is in the second step.
        delay_mock.assert_called_once_with(
            version_pk=version.pk, event_ids=[WEBHOOK_ON_VERSION_SCANNED]
        )
        assert 'Found 1 version(s) waiting on scanners (force=True).' in output
        assert f'version {version.pk}' in output

    def test_does_nothing_without_force(self, delay_mock):
        version = self._create_waiting_version()

        output = self._run()

        assert not delay_mock.called
        assert 'Found 1 version(s) waiting on scanners (force=False).' in output
        assert f'version {version.pk}' in output

    def test_ignores_versions_not_old_enough(self, delay_mock):
        self._create_waiting_version(created=datetime.now() - timedelta(hours=2))

        self._run('--force')

        assert not delay_mock.called

    def test_ignores_versions_without_not_waiting_on_scanners(self, delay_mock):
        self._create_waiting_version(is_waiting_on_scanners=False)

        self._run('--force')

        assert not delay_mock.called

    def test_ignores_versions_without_a_summary(self, delay_mock):
        version_factory(
            addon=addon_factory(),
            file_kw={'status': amo.STATUS_AWAITING_REVIEW},
        ).update(created=self.days_ago(3))

        self._run('--force')

        assert not delay_mock.called

    def test_ignores_versions_that_are_not_auto_approvable_anymore(self, delay_mock):
        version = self._create_waiting_version()
        version.file.update(status=amo.STATUS_APPROVED)

        self._run('--force')

        assert not delay_mock.called

    def test_ignores_deleted_versions(self, delay_mock):
        version = self._create_waiting_version()
        version.delete()

        output = self._run('--force')

        assert not delay_mock.called
        assert 'Found 0 version(s) waiting on scanners (force=True).' in output
