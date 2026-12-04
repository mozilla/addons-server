import uuid
from datetime import date, datetime, timedelta

from django.conf import settings
from django.core import mail
from django.core.management import call_command

import pytest
import responses

from olympia import amo
from olympia.amo.tests import TestCase, addon_factory, user_factory, version_factory
from olympia.constants.abuse import DECISION_ACTIONS
from olympia.constants.scanners import YARA
from olympia.reviewers.models import NeedsHumanReview
from olympia.scanners.models import ScannerRule
from olympia.users.models import (
    RESTRICTION_TYPES,
    EmailUserRestriction,
    IPNetworkUserRestriction,
)

from ..models import (
    AbuseReport,
    CinderJob,
    CinderQueueMove,
    ContentDecision,
    ContentDecisionRestriction,
)


@pytest.mark.django_db
def test_retry_unreported_abuse_reports():
    addon = addon_factory()
    reported_job = CinderJob.objects.create()
    reported = AbuseReport.objects.create(
        guid=addon.guid,
        reason=AbuseReport.REASONS.HATEFUL_VIOLENT_DECEPTIVE,
        cinder_job=reported_job,
    )
    unreported = AbuseReport.objects.create(
        guid=addon.guid, reason=AbuseReport.REASONS.HATEFUL_VIOLENT_DECEPTIVE
    )
    notactionable = AbuseReport.objects.create(
        guid=addon.guid, reason=AbuseReport.REASONS.FEEDBACK_SPAM
    )
    responses.add(
        responses.POST,
        f'{settings.CINDER_SERVER_URL}v1/create_report',
        json={'job_id': '1234-xyz'},
        status=201,
    )

    call_command('retry_unreported_abuse_reports')

    assert reported.reload().cinder_job == reported_job  # not changed
    assert unreported.reload().cinder_job is not None
    assert unreported.cinder_job.job_id == '1234-xyz'
    assert notactionable.reload().cinder_job is None
    assert len(responses.calls) == 1


class TestAutoResolveReports(TestCase):
    def setUp(self):
        user_factory(id=settings.TASK_USER_ID)

    def test_auto_resolve_reviewed_handled(self):
        addon1 = addon_factory(version_kw={'human_review_date': datetime.now()})
        job1 = CinderJob.objects.create(
            job_id='1', resolvable_in_reviewer_tools=True, target_addon=addon1
        )
        AbuseReport.objects.create(
            guid=addon1.guid,
            cinder_job=job1,
        )
        unreviewed = version_factory(
            addon=addon1, file_kw={'status': amo.STATUS_AWAITING_REVIEW}
        )
        job_not_reviewed = CinderJob.objects.create(
            job_id='nope', resolvable_in_reviewer_tools=True, target_addon=addon1
        )
        AbuseReport.objects.create(
            guid=addon1.guid,
            addon_version=unreviewed.version,
            cinder_job=job_not_reviewed,
        )
        addon2 = addon_factory(version_kw={'human_review_date': datetime.now()})
        job2 = CinderJob.objects.create(
            job_id='2', resolvable_in_reviewer_tools=True, target_addon=addon2
        )
        AbuseReport.objects.create(
            guid=addon2.guid,
            addon_version=addon2.current_version.version,
            cinder_job=job2,
        )
        assert CinderJob.objects.unresolved().count() == 3
        responses.add(
            responses.POST,
            f'{settings.CINDER_SERVER_URL}v1/jobs/{job1.job_id}/decision',
            json={'uuid': uuid.uuid4().hex},
            status=201,
        )
        responses.add(
            responses.POST,
            f'{settings.CINDER_SERVER_URL}v1/jobs/{job2.job_id}/decision',
            json={'uuid': uuid.uuid4().hex},
            status=201,
        )
        NeedsHumanReview.objects.create(
            reason=NeedsHumanReview.REASONS.ABUSE_ADDON_VIOLATION,
            version=unreviewed,
        )
        NeedsHumanReview.objects.create(
            reason=NeedsHumanReview.REASONS.ABUSE_ADDON_VIOLATION,
            version=addon2.current_version,
        )
        call_command('auto_resolve_reports')

        assert CinderJob.objects.unresolved().count() == 1
        assert CinderJob.objects.unresolved().get() == job_not_reviewed
        assert job1.reload().final_decision
        assert job1.final_decision.action == DECISION_ACTIONS.AMO_CLOSED_NO_ACTION
        assert (
            job1.final_decision.metadata['automation_source']
            == 'auto_resolve_reports command'
        )
        assert job2.reload().final_decision
        assert job2.final_decision.action == DECISION_ACTIONS.AMO_CLOSED_NO_ACTION
        assert (
            job2.final_decision.metadata['automation_source']
            == 'auto_resolve_reports command'
        )
        # NHRs should be cleared.
        assert not NeedsHumanReview.objects.filter(
            version__addon=addon1, is_active=True
        ).exists()
        assert not NeedsHumanReview.objects.filter(
            version__addon=addon2, is_active=True
        ).exists()

    def test_auto_resolve_force_reviewer(self):
        addon1 = addon_factory()
        job1 = CinderJob.objects.create(
            job_id='1', resolvable_in_reviewer_tools=True, target_addon=addon1
        )
        AbuseReport.objects.create(
            guid=addon1.guid, cinder_job=job1, reporter_email='some1@user'
        )
        unreviewed = version_factory(
            addon=addon1, file_kw={'status': amo.STATUS_AWAITING_REVIEW}
        )
        job_not_reviewer_tools = CinderJob.objects.create(
            job_id='nope', resolvable_in_reviewer_tools=False, target_addon=addon1
        )
        AbuseReport.objects.create(
            guid=addon1.guid,
            addon_version=unreviewed.version,
            cinder_job=job_not_reviewer_tools,
            reporter_email='somenot@user',
        )
        addon2 = addon_factory()
        job2 = CinderJob.objects.create(
            job_id='2', resolvable_in_reviewer_tools=True, target_addon=addon2
        )
        AbuseReport.objects.create(
            guid=addon2.guid,
            addon_version=addon2.current_version.version,
            cinder_job=job2,
            reporter=user_factory(email='some2@user'),
        )
        job_appeal = CinderJob.objects.create(
            job_id='appeal', resolvable_in_reviewer_tools=True, target_addon=addon2
        )
        CinderJob.objects.create(
            job_id='appealled',
            decision=ContentDecision.objects.create(
                addon=addon2,
                action=DECISION_ACTIONS.AMO_DISABLE_ADDON,
                appeal_job=job_appeal,
            ),
        )
        assert CinderJob.objects.unresolved().count() == 4
        responses.add(
            responses.POST,
            f'{settings.CINDER_SERVER_URL}v1/jobs/{job1.job_id}/decision',
            json={'uuid': uuid.uuid4().hex},
            status=201,
        )
        responses.add(
            responses.POST,
            f'{settings.CINDER_SERVER_URL}v1/jobs/{job2.job_id}/decision',
            json={'uuid': uuid.uuid4().hex},
            status=201,
        )
        NeedsHumanReview.objects.create(
            reason=NeedsHumanReview.REASONS.ABUSE_ADDON_VIOLATION,
            version=unreviewed,
        )
        NeedsHumanReview.objects.create(
            reason=NeedsHumanReview.REASONS.ABUSE_ADDON_VIOLATION,
            version=addon2.current_version,
        )
        call_command('auto_resolve_reports', '--force-reviewer')

        assert CinderJob.objects.unresolved().count() == 2
        assert set(CinderJob.objects.unresolved().all()) == {
            job_not_reviewer_tools,
            job_appeal,
        }
        assert job1.reload().final_decision
        assert job1.final_decision.action == DECISION_ACTIONS.AMO_CLOSED_NO_ACTION
        assert (
            job1.final_decision.metadata['automation_source']
            == 'auto_resolve_reports command'
        )
        assert job2.reload().final_decision
        assert job2.final_decision.action == DECISION_ACTIONS.AMO_CLOSED_NO_ACTION
        assert (
            job2.final_decision.metadata['automation_source']
            == 'auto_resolve_reports command'
        )
        # NHRs should be cleared.
        assert not NeedsHumanReview.objects.filter(
            version__addon=addon1, is_active=True
        ).exists()
        assert not NeedsHumanReview.objects.filter(
            version__addon=addon2, is_active=True
        ).exists()
        assert len(mail.outbox) == 2
        assert {tuple(email.recipients()) for email in mail.outbox} == {
            ('some1@user',),
            ('some2@user',),
        }

    def test_auto_resolve_before_date(self):
        today = date.today()
        addon = addon_factory(version_kw={'human_review_date': datetime.now()})
        job_old = CinderJob.objects.create(
            job_id='1',
            resolvable_in_reviewer_tools=True,
            target_addon=addon,
        )
        AbuseReport.objects.create(
            guid=job_old.target_addon.guid,
            cinder_job=job_old,
            created=today - timedelta(days=5),
            reporter_email='some1@user',
        )
        job_new = CinderJob.objects.create(
            job_id='nope',
            resolvable_in_reviewer_tools=True,
            target_addon=addon,
        )
        AbuseReport.objects.create(
            guid=job_new.target_addon.guid,
            cinder_job=job_new,
            created=today - timedelta(days=1),
        )
        job_mixed = CinderJob.objects.create(
            job_id='2',
            resolvable_in_reviewer_tools=True,
            target_addon=addon_factory(
                version_kw={'human_review_date': datetime.now()}
            ),
        )
        AbuseReport.objects.create(
            guid=job_mixed.target_addon.guid,
            addon_version=job_mixed.target_addon.current_version.version,
            cinder_job=job_mixed,
            created=(
                datetime.combine(today, datetime.min.time())
                - timedelta(days=3, seconds=5)
            ),
        )
        AbuseReport.objects.create(
            guid=job_mixed.target_addon.guid,
            addon_version=job_mixed.target_addon.current_version.version,
            cinder_job=job_mixed,
            created=(datetime.combine(today, datetime.min.time()) - timedelta(days=2)),
        )
        assert CinderJob.objects.unresolved().count() == 3
        responses.add(
            responses.POST,
            f'{settings.CINDER_SERVER_URL}v1/jobs/{job_old.job_id}/decision',
            json={'uuid': uuid.uuid4().hex},
            status=201,
        )
        responses.add(
            responses.POST,
            f'{settings.CINDER_SERVER_URL}v1/jobs/{job_mixed.job_id}/decision',
            json={'uuid': uuid.uuid4().hex},
            status=201,
        )
        before_date = today - timedelta(days=3)  # set a date in the past
        call_command('auto_resolve_reports', before=str(before_date))

        assert CinderJob.objects.unresolved().count() == 2
        assert set(CinderJob.objects.unresolved().all()) == {job_new, job_mixed}
        assert job_old.reload().final_decision
        assert job_old.final_decision.action == DECISION_ACTIONS.AMO_CLOSED_NO_ACTION
        assert (
            job_old.final_decision.metadata['automation_source']
            == 'auto_resolve_reports command'
        )
        assert len(mail.outbox) == 1
        assert mail.outbox[0].recipients() == ['some1@user']

    def test_auto_resolve_forwarded_job(self):
        addon1 = addon_factory(version_kw={'human_review_date': datetime.now()})
        job_forwarded = CinderJob.objects.create(
            job_id='forwarded', resolvable_in_reviewer_tools=True, target_addon=addon1
        )
        AbuseReport.objects.create(
            guid=addon1.guid,
            cinder_job=job_forwarded,
        )
        CinderQueueMove.objects.create(cinder_job=job_forwarded)

        # the following jobs shouldn't be auto resolved
        addon2 = addon_factory(version_kw={'human_review_date': datetime.now()})
        job_legal_reason = CinderJob.objects.create(
            job_id='legal', resolvable_in_reviewer_tools=True, target_addon=addon2
        )
        AbuseReport.objects.create(
            guid=addon2.guid,
            cinder_job=job_legal_reason,
            reason=AbuseReport.REASONS.ILLEGAL,
        )
        CinderQueueMove.objects.create(cinder_job=job_legal_reason)

        addon3 = addon_factory(version_kw={'human_review_date': datetime.now()})
        job_appeal = CinderJob.objects.create(
            job_id='appeal', resolvable_in_reviewer_tools=True, target_addon=addon3
        )
        job_appealed = CinderJob.objects.create(
            job_id='appealled',
            decision=ContentDecision.objects.create(
                addon=addon3,
                action=DECISION_ACTIONS.AMO_DISABLE_ADDON,
                appeal_job=job_appeal,
            ),
        )
        AbuseReport.objects.create(
            guid=addon3.guid,
            cinder_job=job_appealed,
        )
        CinderQueueMove.objects.create(cinder_job=job_appeal)

        addon4 = addon_factory(version_kw={'human_review_date': datetime.now()})
        job_second_level = CinderJob.objects.create(
            job_id='2nd level', resolvable_in_reviewer_tools=True, target_addon=addon4
        )
        ContentDecision.objects.create(
            cinder_job=job_second_level,
            addon=addon4,
            action=DECISION_ACTIONS.AMO_REQUEUE,
            override_of=ContentDecision.objects.create(
                cinder_job=job_second_level,
                addon=addon4,
                action=DECISION_ACTIONS.AMO_DISABLE_ADDON,
            ),
        )
        AbuseReport.objects.create(
            guid=addon4.guid,
            cinder_job=job_second_level,
        )

        assert CinderJob.objects.unresolved().count() == 4
        responses.add(
            responses.POST,
            f'{settings.CINDER_SERVER_URL}v1/jobs/{job_forwarded.job_id}/decision',
            json={'uuid': uuid.uuid4().hex},
            status=201,
        )
        NeedsHumanReview.objects.create(
            reason=NeedsHumanReview.REASONS.CINDER_ESCALATION,
            version=addon1.current_version,
        )

        call_command('auto_resolve_reports')

        assert CinderJob.objects.unresolved().count() == 3
        assert list(CinderJob.objects.unresolved().all()) == [
            job_legal_reason,
            job_appeal,
            job_second_level,
        ]
        assert job_forwarded.reload().final_decision
        assert (
            job_forwarded.final_decision.action == DECISION_ACTIONS.AMO_CLOSED_NO_ACTION
        )
        assert (
            job_forwarded.final_decision.metadata['automation_source']
            == 'auto_resolve_reports command'
        )
        # NHR should be cleared.
        assert not NeedsHumanReview.objects.filter(
            version__addon=addon1, is_active=True
        ).exists()


class TestBackfillContentDecisionRestrictions(TestCase):
    def setUp(self):
        self.rule = ScannerRule.objects.create(scanner=YARA, name='Some yara rule')
        self.addon = addon_factory(users=[user_factory()])
        self.version = version_factory(addon=self.addon)
        self.action_date = datetime(2026, 6, 1, 12, 0, 0)
        self.decision = self._decision()

    def _decision(self, action_date=None):
        action_date = action_date or self.action_date
        decision = ContentDecision.objects.create(
            addon=self.addon,
            action=DECISION_ACTIONS.AMO_BLOCK_ADDON,
            metadata={
                'scanner_match_rule': self.rule.pk,
                'scanner_match_version': self.version.pk,
            },
            action_date=action_date,
        )
        return decision

    def _get_reason(self, addon=None):
        addon = addon or self.addon
        return (
            f'Automatically added because of a match by rule "{self.rule}" on Addon '
            f'{addon.pk} Version {self.version.pk}.'
        )

    def _email_restriction(self, *, created=None, **kwargs):
        restriction = EmailUserRestriction.objects.create(
            **{
                'restriction_type': RESTRICTION_TYPES.ADDON_SUBMISSION,
                'reason': self._get_reason(),
                **kwargs,
            }
        )
        restriction.update(created=created or self.action_date)
        return restriction

    def _ip_restriction(self, *, created=None, **kwargs):
        restriction = IPNetworkUserRestriction.objects.create(
            **{
                'restriction_type': RESTRICTION_TYPES.ADDON_SUBMISSION,
                'reason': self._get_reason(),
                **kwargs,
            }
        )
        restriction.update(created=created or self.action_date)
        return restriction

    def test_backfill(self):
        email_restriction = self._email_restriction(email_pattern='author@example.com')
        # A second author restricted by the same decision shares the same reason.
        email_restriction2 = self._email_restriction(
            email_pattern='other-author@example.com'
        )
        ip_restriction = self._ip_restriction(network='1.2.3.4/32')

        call_command('backfill_contentdecisionrestrictions')

        assert set(
            self.decision.restrictions.values_list('user_restriction', 'ip_restriction')
        ) == {
            (email_restriction.pk, None),
            (email_restriction2.pk, None),
            (None, ip_restriction.pk),
        }

    def test_backfill_only_links_relevant_restrictions(self):
        in_window = self._email_restriction(
            email_pattern='in@example.com',
            created=self.action_date + timedelta(minutes=1),
        )
        # Same reason but created well before the action (i.e. a restriction that
        # already existed) or well after it - not created by this decision.
        self._email_restriction(
            email_pattern='before@example.com',
            created=self.action_date - timedelta(hours=1),
        )
        self._email_restriction(
            email_pattern='after@example.com',
            created=self.action_date + timedelta(hours=1),
        )
        # Different addon/version/rule -> different reason -> not linked.
        self._email_restriction(
            email_pattern='someone@example.com',
            reason=self._get_reason(addon=addon_factory()),
        )
        # Right reason but approval restriction type (not created by block action).
        self._email_restriction(
            email_pattern='approval@example.com',
            restriction_type=RESTRICTION_TYPES.ADDON_APPROVAL,
        )

        call_command('backfill_contentdecisionrestrictions')

        assert list(
            self.decision.restrictions.values_list('user_restriction', flat=True)
        ) == [in_window.pk]

    def test_backfill_skips_decisions_already_backfilled(self):
        email_restriction = self._email_restriction(email_pattern='author@example.com')
        ContentDecisionRestriction.objects.create(
            decision=self.decision, user_restriction=email_restriction
        )

        call_command('backfill_contentdecisionrestrictions')

        # Not re-created: still exactly one link.
        assert self.decision.restrictions.count() == 1

    def test_backfill_ignores(self):
        self._email_restriction(email_pattern='author@example.com')
        # Before the 2026-01-01 cut-off.
        self.decision.update(action_date=datetime(2025, 6, 1))

        call_command('backfill_contentdecisionrestrictions')
        assert not self.decision.restrictions.exists()

        # Right date but not a block action.
        self.decision.update(
            action_date=self.action_date,
            action=DECISION_ACTIONS.AMO_DISABLE_ADDON,
        )
        call_command('backfill_contentdecisionrestrictions')
        assert not self.decision.restrictions.exists()

        # A block decision not caused by a scanner match has no metadata to
        # reconstruct the restriction reason from.
        self.decision.update(action=DECISION_ACTIONS.AMO_BLOCK_ADDON, metadata={})

        call_command('backfill_contentdecisionrestrictions')
        assert not self.decision.restrictions.exists()

        # The rule referenced in the metadata does not exist, so we can't reconstruct
        # the reason: the decision is skipped rather than crashing.
        self.decision.update(
            metadata={
                'scanner_match_rule': 123456,
                'scanner_match_version': self.version.pk,
            }
        )

        call_command('backfill_contentdecisionrestrictions')
        assert not self.decision.restrictions.exists()

        self.decision.update(
            metadata={
                'scanner_match_rule': self.rule.pk,
                'scanner_match_version': self.version.pk,
            }
        )

        call_command('backfill_contentdecisionrestrictions')
        assert self.decision.restrictions.exists()
