from datetime import date, datetime, timedelta
from itertools import chain
from string import Formatter

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import models
from django.db.models import Exists, OuterRef, Q
from django.db.transaction import atomic
from django.urls import reverse
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _

from requests import RequestException

import olympia.core.logger
from olympia import amo
from olympia.addons.models import Addon
from olympia.amo.enum import EnumChoices
from olympia.amo.models import BaseQuerySet, ManagerBase, ModelBase
from olympia.amo.templatetags.jinja_helpers import absolutify
from olympia.bandwagon.models import Collection
from olympia.constants.abuse import (
    APPEAL_EXPIRATION_DAYS,
    DECISION_ACTIONS,
    DECISION_SOURCES,
    ILLEGAL_CATEGORIES,
    ILLEGAL_SUBCATEGORIES,
    POLICY_EXPOSURE,
)
from olympia.ratings.models import Rating
from olympia.users.models import UserProfile
from olympia.versions.models import Version, VersionReviewerFlags

from .actions import (
    CONTENT_ACTION_FROM_DECISION_ACTION,
    ContentActionTargetAppealApprove,
    ContentActionTargetAppealRemovalAffirmation,
)
from .cinder import (
    CinderAddon,
    CinderAddonContentReview,
    CinderAddonHandledByReviewers,
    CinderCollection,
    CinderRating,
    CinderReport,
    CinderUnauthenticatedReporter,
    CinderUser,
)
from .utils import filter_enforcement_actions, split_enforcement_actions


log = olympia.core.logger.getLogger('z.abuse')


class CinderJobQuerySet(BaseQuerySet):
    def for_addon(self, addon):
        return self.filter(target_addon=addon).order_by('-pk')

    def unresolved(self):
        return self.filter(
            Q(decisions__isnull=True)
            | Q(
                # i.e. the latest decision is a requeue
                decisions__action=DECISION_ACTIONS.AMO_REQUEUE,
                decisions__overridden_by__isnull=True,
            )
        )

    def resolvable_in_reviewer_tools(self):
        return self.filter(resolvable_in_reviewer_tools=True)


class CinderJobManager(ManagerBase):
    _queryset_class = CinderJobQuerySet

    def for_addon(self, addon):
        return self.get_queryset().for_addon(addon)

    def unresolved(self):
        return self.get_queryset().unresolved()

    def resolvable_in_reviewer_tools(self):
        return self.get_queryset().resolvable_in_reviewer_tools()

    def create(self, **kwargs):
        decision = kwargs.pop('decision', None)
        obj = super().create(**kwargs)
        if decision:
            decision.update(cinder_job=obj)
        return obj


class CinderJob(ModelBase):
    job_id = models.CharField(max_length=36, unique=True, null=True)
    target_addon = models.ForeignKey(
        to=Addon, blank=True, null=True, on_delete=models.deletion.SET_NULL
    )
    resolvable_in_reviewer_tools = models.BooleanField(default=None, null=True)
    content_review = models.BooleanField(default=False, null=True)

    objects = CinderJobManager()

    class Meta:
        constraints = [
            models.CheckConstraint(name='no_empty_job_id', condition=~Q(job_id=''))
        ]

    @property
    def final_decision(self):
        return self.decisions.last()

    @property
    def target(self):
        if self.target_addon_id:
            # if this was a job from an abuse report for an addon we've set target_addon
            return self.target_addon
        elif final_decision := self.final_decision:
            # if there is already a decision target will be set there
            return final_decision.target
        elif self.is_appeal:
            # if this is an appeal job the decision will have the target
            return self.appealed_decisions.first().target
        else:
            # otherwise, look in the initial abuse report for the target
            # this works because all reports for a single job are for the same target.
            if initial_report := self.abusereport_set.first():
                return initial_report.target
            return None

    @property
    def all_abuse_reports(self):
        return [
            *chain.from_iterable(
                decision.cinder_job.all_abuse_reports
                for decision in self.appealed_decisions.all()
                if decision.cinder_job
            ),
            *self.abusereport_set.all(),
        ]

    @property
    def is_appeal(self):
        return bool(self.appealed_decisions.exists())

    @property
    def is_developer_appeal(self):
        return self.appealed_decisions.filter(appeals__reporter_report=None).exists()

    @classmethod
    def get_entity_helper(
        cls,
        target,
        *,
        resolved_in_reviewer_tools,
        is_content_review=None,
        addon_version_string=None,
    ):
        if isinstance(target, Addon):
            if is_content_review:
                return CinderAddonContentReview(target)
            elif resolved_in_reviewer_tools:
                return CinderAddonHandledByReviewers(
                    target,
                    versions_strings=[addon_version_string]
                    if addon_version_string
                    else None,
                )
            else:
                return CinderAddon(target)
        elif isinstance(target, UserProfile):
            return CinderUser(target)
        elif isinstance(target, Rating):
            return CinderRating(target)
        elif isinstance(target, Collection):
            return CinderCollection(target)

    @classmethod
    def get_cinder_reporter(cls, abuse):
        reporter = None
        if abuse.reporter:
            reporter = CinderUser(abuse.reporter)
        elif abuse.reporter_name or abuse.reporter_email:
            reporter = CinderUnauthenticatedReporter(
                abuse.reporter_name, abuse.reporter_email
            )
        return reporter

    def should_auto_resolve(self):
        target = self.target
        is_disabled = (
            getattr(target, 'deleted', False)
            or getattr(target, 'banned', False)
            or getattr(target, 'status', -1) == amo.STATUS_DISABLED
        )
        reports = list(
            self.abusereport_set.values_list('reason', 'addon_version', named=True)
        )
        version_qs = Version.objects.filter(
            addon=self.target_addon,
            version__in=[
                report.addon_version for report in reports if report.addon_version
            ],
        ).values_list('version', 'human_review_date', named=True)
        versions = {v.version: v for v in version_qs} if self.target_addon else {}
        current_version = getattr(target, 'current_version', None) or Version()
        is_human_reviewed = (
            # it's a reviewer handled report/job
            self.resolvable_in_reviewer_tools
            # there are reports
            and reports
            # none are for a legal reason
            and all(report.reason != AbuseReport.REASONS.ILLEGAL for report in reports)
            # all reported versions are human_reviewed already, or current version is
            and all(
                versions.get(report.addon_version, current_version).human_review_date
                for report in reports
            )
        )
        return not self.is_appeal and (is_disabled or is_human_reviewed)

    def handle_already_moderated(self, abuse_report, entity_helper, metadata=None):
        decision = ContentDecision.objects.create(
            addon=(self.target_addon if self.target_addon_id else abuse_report.addon),
            rating=getattr(abuse_report, 'rating', None),
            collection=getattr(abuse_report, 'collection', None),
            user=getattr(abuse_report, 'user', None),
            action=DECISION_ACTIONS.AMO_CLOSED_NO_ACTION,
            action_date=datetime.now(),
            reviewer_user_id=settings.TASK_USER_ID,
            cinder_job=self,
            override_of=self.final_decision,
            metadata=metadata or {},
        )
        decision.policies.set(
            CinderPolicy.objects.filter(
                enforcement_actions__contains=decision.action.api_value
            )
        )
        decision.report_to_cinder(entity_helper)
        self.notify_reporters(decision.get_action_helper())

    @classmethod
    def report(cls, abuse_report):
        report_entity = CinderReport(abuse_report)
        reporter_entity = cls.get_cinder_reporter(abuse_report)
        entity_helper = cls.get_entity_helper(
            abuse_report.target,
            addon_version_string=abuse_report.addon_version,
            resolved_in_reviewer_tools=False,
        )
        job_id = entity_helper.report(report=report_entity, reporter=reporter_entity)
        with atomic():
            cinder_job, _ = CinderJob.objects.get_or_create(
                job_id=job_id,
                defaults={
                    'target_addon': abuse_report.addon,
                    'resolvable_in_reviewer_tools': False,
                },
            )
            abuse_report.update(cinder_job=cinder_job)
        if cinder_job.should_auto_resolve():
            cinder_job.handle_already_moderated(abuse_report, entity_helper)
            # if we are auto resolving this we don't need the additional context
        else:
            # Additional context can take a while, so it is reported outside the
            # atomic() block so that the transaction can be committed quickly,
            # ensuring the CinderJob exists as soon as possible (we need it to
            # process any decisions). We don't need the database anymore at this
            # point anyway.
            try:
                entity_helper.report_additional_context()
            except RequestException as exc:
                # we don't these additional requests to be retried, so reraise
                raise ConnectionError from exc

            entity_helper.post_report(job=cinder_job)

    def notify_reporters(self, action_helper):
        action_helper.notify_reporters(
            reporter_abuse_reports=self.abusereport_set.all(),
            is_appeal=False,
        )
        appellants = AbuseReport.objects.filter(
            cinderappeal__decision__in=self.appealed_decisions.all()
        )
        action_helper.notify_reporters(
            reporter_abuse_reports=appellants, is_appeal=True
        )

    @classmethod
    def create_and_execute_decision(
        cls,
        job,
        *,
        target,
        decision_cinder_id,
        decision_actions,
        decision_notes,
        policy_ids,
        job_queue,
        override_of=None,
    ):
        """Process a decision as sent by the webhook. If a decision with that
        `decision_cinder_id` already exists, do nothing.

        Note: job can be None if the decision is made on a job that we don't know about,
        e.g. a job created by a workflow event for content review, rather than an abuse
        report, or manual decision (optionally, `override_of` too).
        """
        # We expect decision_actions to be correctly ordered already.
        # process_webhook_payload_decision validates the actions and orders them.
        primary_action, followup_actions = decision_actions[0], decision_actions[1:]

        # appeals on REJECT_VERSION_ADDON need target_versions redefining.
        if job and (
            appealed_ids := job.appealed_decisions.filter(
                action=DECISION_ACTIONS.AMO_REJECT_VERSION_ADDON
            ).values_list('id', flat=True)
        ):
            target_versions = Version.objects.filter(
                contentdecision__id__in=appealed_ids
            ).no_transforms()
            # Also, if the decision was made in Cinder it'll be sent as DISABLE_ADDON
            if primary_action == DECISION_ACTIONS.AMO_DISABLE_ADDON:
                # but it's really the same action as before
                primary_action = DECISION_ACTIONS.AMO_REJECT_VERSION_ADDON
        else:
            target_versions = None

        decision, created = ContentDecision.objects.get_or_create(
            cinder_id=decision_cinder_id,
            defaults={
                'addon': target if isinstance(target, Addon) else None,
                'rating': target if isinstance(target, Rating) else None,
                'collection': target if isinstance(target, Collection) else None,
                'user': target if isinstance(target, UserProfile) else None,
                'action': primary_action,
                'private_notes': decision_notes[
                    : ContentDecision._meta.get_field('reasoning').max_length
                ],
                'override_of': job.final_decision if job else override_of,
                'cinder_job': job,
                'from_job_queue': job_queue,
            },
        )
        if created:
            for action in followup_actions:
                ContentDecisionFollowupAction.objects.create(
                    decision=decision, action=action
                )
            policies = CinderPolicy.objects.filter(
                uuid__in=policy_ids
            ).without_parents_if_their_children_are_present()
            decision.policies.add(*policies)
            if target_versions:
                decision.target_versions.set(target_versions)
            # no need to report - it came from Cinder
            decision.execute_action()
            decision.send_notifications()
        return created

    def process_queue_move(self, *, new_queue, notes):
        CinderQueueMove.objects.create(cinder_job=self, notes=notes, to_queue=new_queue)
        if new_queue == CinderAddonHandledByReviewers(self.target).queue:
            # now escalated
            entity_helper = CinderJob.get_entity_helper(
                self.target, resolved_in_reviewer_tools=True
            )
            self.update(resolvable_in_reviewer_tools=True)
            if self.should_auto_resolve() and (report := self.abusereport_set.first()):
                self.handle_already_moderated(report, entity_helper)
            else:
                entity_helper.post_queue_move(job=self)
        elif self.resolvable_in_reviewer_tools:
            # now not escalated
            log.debug(
                'Job %s has moved out of AMO handled queue, but this is not yet '
                'supported',
                self.id,
            )
        else:
            log.debug(
                'Job %s has moved, but not in or out of AMO handled queue', self.id
            )

    def clear_needs_human_review_flags(self):
        from olympia.reviewers.models import NeedsHumanReview

        # We don't want to clear a NeedsHumanReview caused by a job that
        # isn't resolved yet, but there is no link between NHR and jobs.
        # So for each possible reason, we look if there are unresolved jobs
        # and only clear NHR for that reason if there aren't any jobs left.
        addon = self.final_decision.addon
        base_unresolved_jobs_qs = (
            self.__class__.objects.for_addon(addon)
            .unresolved()
            .resolvable_in_reviewer_tools()
        )
        if (
            (decision_actions := tuple(self.decisions.values_list('action', flat=True)))
            # i.e. was the previous decision before the current a requeue
            and len(decision_actions) >= 2
            and decision_actions[-2] == DECISION_ACTIONS.AMO_REQUEUE
        ):
            has_unresolved_jobs_with_similar_reason = base_unresolved_jobs_qs.filter(
                decisions__action=DECISION_ACTIONS.AMO_REQUEUE,
                decisions__overridden_by__isnull=True,
            ).exists()
            reasons = {NeedsHumanReview.REASONS.SECOND_LEVEL_REQUEUE}
        elif self.queue_moves.exists():
            has_unresolved_jobs_with_similar_reason = base_unresolved_jobs_qs.filter(
                queue_moves__id__gt=0
            ).exists()
            reasons = {
                NeedsHumanReview.REASONS.CINDER_ESCALATION,
                NeedsHumanReview.REASONS.CINDER_APPEAL_ESCALATION,
            }
        elif self.is_appeal:
            has_unresolved_jobs_with_similar_reason = base_unresolved_jobs_qs.filter(
                appealed_decisions__isnull=False
            ).exists()
            reasons = {NeedsHumanReview.REASONS.ADDON_REVIEW_APPEAL}
        else:
            # If the job we're resolving was not an appeal or escalation
            # then all abuse reports are considered dealt with.
            has_unresolved_jobs_with_similar_reason = None
            reasons = {NeedsHumanReview.REASONS.ABUSE_ADDON_VIOLATION}
        if not has_unresolved_jobs_with_similar_reason:
            NeedsHumanReview.objects.filter(
                version__addon_id=addon.id, is_active=True, reason__in=reasons
            ).update(is_active=False)
            addon.update_all_due_dates()


class AbuseReportQuerySet(BaseQuerySet):
    def for_addon(self, addon):
        return (
            self.filter(
                models.Q(guid=addon.addonguid_guid)
                | models.Q(user__in=addon.listed_authors)
            )
            .select_related('user')
            .order_by('-created')
        )


class AbuseReportManager(ManagerBase):
    _queryset_class = AbuseReportQuerySet

    def for_addon(self, addon):
        return self.get_queryset().for_addon(addon)

    @classmethod
    def is_individually_actionable_q(cls):
        """A Q object to filter on Abuse reports reportable under DSA, so should be sent
        to Cinder."""
        current_version = Addon.objects.filter(
            guid=OuterRef('guid'), _current_version__isnull=False
        )
        listed_version = Version.unfiltered.filter(
            addon__guid=OuterRef('guid'),
            version=OuterRef('addon_version'),
            channel=amo.CHANNEL_LISTED,
        )
        not_addon = Q(guid__isnull=True)
        current_or_version_exists = Exists(listed_version) | (
            (Q(addon_version='') | Q(addon_version__isnull=True))
            & Exists(current_version)
        )
        return Q(
            not_addon | current_or_version_exists,
            reason__in=AbuseReport.REASONS.INDIVIDUALLY_ACTIONABLE_REASONS.values,
        )


class AbuseReport(ModelBase):
    # Note: those choices don't need to be translated for now, the
    # human-readable values are only exposed in the admin.
    class ADDON_SIGNATURES(EnumChoices):
        CURATED_AND_PARTNER = 1, 'Curated and partner'
        CURATED = 2, 'Curated'
        PARTNER = 3, 'Partner'
        NON_CURATED = 4, 'Non-curated'
        UNSIGNED = 5, 'Unsigned'
        BROKEN = 6, 'Broken'
        UNKNOWN = 7, 'Unknown'
        MISSING = 8, 'Missing'
        PRELIMINARY = 9, 'Preliminary'
        SIGNED = 10, 'Signed'
        SYSTEM = 11, 'System'
        PRIVILEGED = 12, 'Privileged'
        NOT_REQUIRED = 13, 'Not required'

        __empty__ = 'None'

    class REASONS(EnumChoices):
        # Reporting reasons used in Firefox
        DAMAGE = 1, 'Damages computer and/or data'
        SPAM = 2, 'Creates spam or advertising'
        SETTINGS = 3, 'Changes search / homepage / new tab page without informing user'
        # `4` was previously 'New tab takeover' but has been merged into the
        # previous one. We avoid re-using the value.
        BROKEN = 5, 'Doesn’t work, breaks websites, or slows Firefox down'
        POLICY = 6, 'Hateful, violent, or illegal content'
        DECEPTIVE = 7, 'Pretends to be something it’s not'
        # `8` was previously "Doesn't work" but has been merged into the
        # previous one. We avoid re-using the value.
        UNWANTED = 9, "Wasn't wanted / impossible to get rid of"
        # `10` was previously "Other". We avoid re-using the value.
        #
        # Reporting reasons used in AMO Feedback flow - DSA categories
        HATEFUL_VIOLENT_DECEPTIVE = (
            11,
            (
                'DSA: It contains hateful, violent, deceptive, or other inappropriate '
                'content'
            ),
        )
        ILLEGAL = (
            12,
            'DSA: It violates the law or contains content that violates the law',
        )
        POLICY_VIOLATION = 13, "DSA: It violates Mozilla's Add-on Policies"
        SOMETHING_ELSE = 14, 'DSA: Something else'
        # Reporting reasons used in AMO Feedback flow - Feedback (non-DSA) categories
        DOES_NOT_WORK = (
            20,
            'Feedback: It does not work, breaks websites, or slows down Firefox',
        )
        FEEDBACK_SPAM = 21, "Feedback: It's spam"
        OTHER = 127, 'Other'

        __empty__ = 'None'

    # Base reasons shared by all on-AMO content using AMO Feedback flow.
    REASONS.add_subset(
        'CONTENT_REASONS',
        ('HATEFUL_VIOLENT_DECEPTIVE', 'ILLEGAL', 'FEEDBACK_SPAM', 'SOMETHING_ELSE'),
    )
    # Those reasons will be reported to Cinder.
    REASONS.add_subset(
        'INDIVIDUALLY_ACTIONABLE_REASONS',
        ('HATEFUL_VIOLENT_DECEPTIVE', 'ILLEGAL', 'POLICY_VIOLATION', 'SOMETHING_ELSE'),
    )
    # Abuse in these locations are handled by reviewers
    REASONS.add_subset('REVIEWER_HANDLED', ('POLICY_VIOLATION',))

    # https://searchfox.org
    # /mozilla-central/source/toolkit/components/telemetry/Events.yaml#122-131
    # Firefox submits values in lowercase, with '-' and ':' changed to '_'.
    class ADDON_INSTALL_METHODS(EnumChoices):
        AMWEBAPI = 1, 'Add-on Manager Web API'
        LINK = 2, 'Direct link'
        INSTALLTRIGGER = 3, 'Install Trigger'
        INSTALL_FROM_FILE = 4, 'From File'
        MANAGEMENT_WEBEXT_API = 5, 'Webext management API'
        DRAG_AND_DROP = 6, 'Drag & Drop'
        SIDELOAD = 7, 'Sideload'
        # Values between 8 and 13 are obsolete, we use to merge
        # install source and method into addon_install_method before deciding
        # to split the two like Firefox does, so these 6 values are only kept
        # for backwards-compatibility with older reports and older versions of
        # Firefox that still only submit that.
        FILE_URL = 8, 'File URL'
        ENTERPRISE_POLICY = 9, 'Enterprise Policy'
        DISTRIBUTION = 10, 'Included in build'
        SYSTEM_ADDON = 11, 'System Add-on'
        TEMPORARY_ADDON = 12, 'Temporary Add-on'
        SYNC = 13, 'Sync'
        # Back to normal values.
        URL = 14, 'URL'
        # Our own catch-all. The serializer expects it to be called "OTHER".
        OTHER = 127, 'Other'

        __empty__ = 'None'

    class ADDON_INSTALL_SOURCES(EnumChoices):
        ABOUT_ADDONS = 1, 'Add-ons Manager'
        ABOUT_DEBUGGING = 2, 'Add-ons Debugging'
        ABOUT_PREFERENCES = 3, 'Preferences'
        AMO = 4, 'AMO'
        APP_PROFILE = 5, 'App Profile'
        DISCO = 6, 'Disco Pane'
        DISTRIBUTION = 7, 'Included in build'
        EXTENSION = 8, 'Extension'
        ENTERPRISE_POLICY = 9, 'Enterprise Policy'
        FILE_URL = 10, 'File URL'
        GMP_PLUGIN = 11, 'GMP Plugin'
        INTERNAL = 12, 'Internal'
        PLUGIN = 13, 'Plugin'
        RTAMO = 14, 'Return to AMO'
        SYNC = 15, 'Sync'
        SYSTEM_ADDON = 16, 'System Add-on'
        TEMPORARY_ADDON = 17, 'Temporary Add-on'
        UNKNOWN = 18, 'Unknown'
        WINREG_APP_USER = 19, 'Windows Registry (User)'
        WINREG_APP_GLOBAL = 20, 'Windows Registry (Global)'
        APP_SYSTEM_PROFILE = 21, 'System Add-on (Profile)'
        APP_SYSTEM_ADDONS = 22, 'System Add-on (Update)'
        APP_SYSTEM_DEFAULTS = 23, 'System Add-on (Bundled)'
        APP_BUILTIN = 24, 'Built-in Add-on'
        APP_SYSTEM_USER = 25, 'System-wide Add-on (User)'
        APP_GLOBAL = 26, 'Application Add-on'
        APP_SYSTEM_SHARE = 27, 'System-wide Add-on (OS Share)'
        APP_SYSTEM_LOCAL = 28, 'System-wide Add-on (OS Local)'
        # Our own catch-all. The serializer expects it to be called "OTHER".
        OTHER = 127, 'Other'

        __empty__ = 'None'

    class REPORT_ENTRY_POINTS(EnumChoices):
        UNINSTALL = 1, 'Uninstall'
        MENU = 2, 'Menu'
        TOOLBAR_CONTEXT_MENU = 3, 'Toolbar context menu'
        AMO = 4, 'AMO'
        UNIFIED_CONTEXT_MENU = 5, 'Unified extensions context menu'

        __empty__ = 'None'

    class LOCATION(EnumChoices):
        AMO = 1, 'Add-on page on AMO'
        ADDON = 2, 'Inside Add-on'
        BOTH = 3, 'Both on AMO and inside Add-on'

        __empty__ = 'None'

    # Abuse in these locations are handled by reviewers
    LOCATION.add_subset('REVIEWER_HANDLED', ('ADDON', 'BOTH'))

    # NULL if the reporter was not authenticated.
    reporter = models.ForeignKey(
        UserProfile,
        null=True,
        blank=True,
        related_name='abuse_reported',
        on_delete=models.SET_NULL,
        help_text='The user who submitted the report, if authenticated.',
    )
    # name and/or email can be provided instead for unauthenticated reporters
    reporter_email = models.CharField(
        max_length=255,
        default=None,
        null=True,
        help_text='The provided email of the reporter, if not authenticated.',
    )
    reporter_name = models.CharField(
        max_length=255,
        default=None,
        null=True,
        help_text='The provided name of the reporter, if not authenticated.',
    )
    country_code = models.CharField(max_length=2, default=None, null=True)
    # An abuse report can be for an addon, a user or a rating.
    # - If user is set then guid and rating should be null.
    # - If guid is set then user and rating should be null.
    # - If rating is set then user and guid should be null.
    guid = models.CharField(max_length=255, null=True)
    user = models.ForeignKey(
        UserProfile, null=True, related_name='abuse_reports', on_delete=models.SET_NULL
    )
    rating = models.ForeignKey(
        Rating, null=True, related_name='abuse_reports', on_delete=models.SET_NULL
    )
    collection = models.ForeignKey(
        Collection, null=True, related_name='abuse_reports', on_delete=models.SET_NULL
    )
    message = models.TextField(
        blank=True, help_text='The body/content of the abuse report.'
    )

    # Extra optional fields for more information, giving some context that is
    # meant to be extracted automatically by the client (i.e. Firefox) and
    # submitted via the API.
    client_id = models.CharField(
        default=None,
        max_length=64,
        blank=True,
        null=True,
        help_text="The client's hashed telemetry ID.",
    )
    addon_name = models.CharField(
        default=None,
        max_length=255,
        blank=True,
        null=True,
        help_text='The add-on name in the locale used by the client.',
    )
    addon_summary = models.CharField(
        default=None,
        max_length=255,
        blank=True,
        null=True,
        help_text='The add-on summary in the locale used by the client.',
    )
    addon_version = models.CharField(
        default=None, max_length=255, blank=True, null=True
    )
    addon_signature = models.PositiveSmallIntegerField(
        default=None, choices=ADDON_SIGNATURES.choices, blank=True, null=True
    )
    application = models.PositiveSmallIntegerField(
        default=amo.FIREFOX.id, choices=amo.APPS_CHOICES, blank=True, null=True
    )
    application_version = models.CharField(
        default=None, max_length=255, blank=True, null=True
    )
    application_locale = models.CharField(
        default=None, max_length=255, blank=True, null=True
    )
    operating_system = models.CharField(
        default=None, max_length=255, blank=True, null=True
    )
    operating_system_version = models.CharField(
        default=None, max_length=255, blank=True, null=True
    )
    install_date = models.DateTimeField(default=None, blank=True, null=True)
    reason = models.PositiveSmallIntegerField(
        default=None, choices=REASONS.choices, blank=True, null=True
    )
    addon_install_origin = models.CharField(
        # Supposed to be an URL, but the scheme could be moz-foo: or something
        # like that, and it's potentially truncated, so use a CharField and not
        # a URLField. We also don't want to automatically turn this into a
        # clickable link in the admin in case it's dangerous.
        default=None,
        max_length=255,
        blank=True,
        null=True,
    )
    addon_install_method = models.PositiveSmallIntegerField(
        default=None,
        choices=ADDON_INSTALL_METHODS.choices,
        blank=True,
        null=True,
        help_text=(
            'For addon_install_method and addon_install_source specifically,'
            'if an unsupported value is sent, it will be silently changed to other'
            'instead of raising a 400 error.'
        ),
    )
    addon_install_source = models.PositiveSmallIntegerField(
        default=None,
        choices=ADDON_INSTALL_SOURCES.choices,
        blank=True,
        null=True,
        help_text=(
            'For addon_install_method and addon_install_source specifically,'
            'if an unsupported value is sent, it will be silently changed to other'
            'instead of raising a 400 error.'
        ),
    )
    addon_install_source_url = models.CharField(
        # See addon_install_origin above as for why it's not an URLField.
        default=None,
        max_length=255,
        blank=True,
        null=True,
    )
    report_entry_point = models.PositiveSmallIntegerField(
        default=None, choices=REPORT_ENTRY_POINTS.choices, blank=True, null=True
    )
    location = models.PositiveSmallIntegerField(
        default=None,
        choices=LOCATION.choices,
        blank=True,
        null=True,
        help_text=(
            'Where the content being reported is located - on AMO or inside the add-on.'
        ),
    )
    cinder_job = models.ForeignKey(CinderJob, null=True, on_delete=models.SET_NULL)
    illegal_category = models.PositiveSmallIntegerField(
        default=None,
        choices=ILLEGAL_CATEGORIES.choices,
        blank=True,
        null=True,
        help_text='Type of illegal content',
    )
    illegal_subcategory = models.PositiveSmallIntegerField(
        default=None,
        choices=ILLEGAL_SUBCATEGORIES.choices,
        blank=True,
        null=True,
        help_text='Specific violation of illegal content',
    )

    objects = AbuseReportManager()

    class Meta:
        db_table = 'abuse_reports'
        indexes = [
            models.Index(fields=('created',), name='abuse_reports_created_idx'),
            models.Index(fields=('guid',), name='guid_idx'),
        ]
        constraints = [
            models.CheckConstraint(
                name='just_one_of_guid_user_rating_collection_must_be_set',
                condition=(
                    # Abuse is against...
                    # a guid
                    models.Q(
                        ~models.Q(guid=''),
                        guid__isnull=False,
                        user__isnull=True,
                        rating__isnull=True,
                        collection__isnull=True,
                    )
                    # or a user
                    | models.Q(
                        guid__isnull=True,
                        user__isnull=False,
                        rating__isnull=True,
                        collection__isnull=True,
                    )
                    # or a rating
                    | models.Q(
                        guid__isnull=True,
                        user__isnull=True,
                        rating__isnull=False,
                        collection__isnull=True,
                    )
                    # or a collection
                    | models.Q(
                        guid__isnull=True,
                        user__isnull=True,
                        rating__isnull=True,
                        collection__isnull=False,
                    )
                ),
            ),
        ]

    @property
    def type(self):
        if self.guid:
            type_ = 'Addon'
        elif self.user_id:
            type_ = 'User'
        elif self.rating_id:
            type_ = 'Rating'
        elif self.collection_id:
            type_ = 'Collection'
        else:
            type_ = 'Unknown'
        return type_

    def __str__(self):
        name = self.guid or self.user_id or self.rating_id or self.collection_id
        return f'Abuse Report for {self.type} {name}'

    @cached_property
    def addon(self):
        from olympia.addons.models import Addon

        if self.guid:
            return Addon.unfiltered.filter(guid=self.guid).first()
        else:
            return None

    @property
    def target(self):
        """Return the target of the abuse report (Addon, UserProfile...).
        Can return None if it could not be found."""
        if self.user_id:
            return self.user
        elif self.rating_id:
            return self.rating
        elif self.collection_id:
            return self.collection
        else:
            return self.addon

    @property
    def is_individually_actionable(self):
        """Is this abuse report reportable under DSA, so should be sent to Cinder"""
        return AbuseReport.objects.filter(
            AbuseReportManager.is_individually_actionable_q(), id=self.id
        ).exists()

    @property
    def illegal_category_cinder_value(self):
        if not self.illegal_category:
            return None
        # We should send "normalized" constants to Cinder.
        const = ILLEGAL_CATEGORIES(self.illegal_category).name
        return f'STATEMENT_CATEGORY_{const}'

    @property
    def illegal_subcategory_cinder_value(self):
        if not self.illegal_subcategory:
            return None
        # We should send "normalized" constants to Cinder.
        const = ILLEGAL_SUBCATEGORIES(self.illegal_subcategory).name
        return f'KEYWORD_{const}'


class CantBeAppealed(Exception):
    pass


class CinderPolicyQuerySet(models.QuerySet):
    def without_parents_if_their_children_are_present(self):
        """Evaluates the queryset into a list, excluding parents of any child
        policy if present.
        """
        parents_ids = set(
            self.filter(parent__isnull=False).values_list('parent', flat=True)
        )
        return list(self.exclude(pk__in=parents_ids))

    def published(self):
        return self.filter(
            Q(status_in_cinder=CinderPolicy.POLICY_STATUSES.PUBLISHED)
            | Q(status_in_cinder__isnull=True)
        )


class CinderPolicy(ModelBase):
    class POLICY_STATUSES(EnumChoices):
        PUBLISHED = 1, 'Published'
        ARCHIVED = 2, 'Archived'
        DRAFT = 3, 'Draft'
        DELETED_WAS_USED = 4, 'Deleted, is in use'
        DELETED_WAS_REVIEWER = (
            5,
            'Deleted, previously exposed in reviewer tools',
        )

    uuid = models.CharField(max_length=36, unique=True)
    name = models.CharField(max_length=255)
    text = models.TextField()
    parent = models.ForeignKey(
        'self',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='children',
    )
    expose_in_reviewer_tools = models.SmallIntegerField(
        default=POLICY_EXPOSURE.NONE, choices=POLICY_EXPOSURE.choices
    )
    enforcement_actions = models.JSONField(default=list)
    status_in_cinder = models.SmallIntegerField(null=True, choices=POLICY_STATUSES)

    objects = CinderPolicyQuerySet.as_manager()

    class Meta:
        verbose_name_plural = 'Cinder Policies'

    def __str__(self):
        return self.full_name()

    def full_name(self):
        return (
            f'{self.parent.name + ", specifically " if self.parent else ""}{self.name}'
        )

    def full_text(self, *, values=None):
        """Return full text for the policy. Placeholders will be replaced using
        the `values` dictionary, defaulting to empty string."""
        values = values or {}
        text = ''.join(
            (txt or '') + (values.get(key, '') if key else '')
            for txt, key in self.get_text_formatter_pairs()
        )
        return f'{self.full_name()}: {text}'

    @cached_property
    def split_enforcement_actions(self):
        """Returns enums for this policy's enforcement action slugs, split into primary
        and follow-up actions. Cached."""
        return split_enforcement_actions(self.enforcement_actions or [])

    @classmethod
    def get_full_texts(cls, policies, *, values=None):
        values = values or {}
        return [policy.full_text(values=values.get(policy.uuid)) for policy in policies]

    def get_text_formatter_pairs(self):
        return [(text, key) for text, key, _, _ in Formatter().parse(self.text)]

    def clean(self):
        super().clean()
        self.clean_enforcement_actions()

    def clean_enforcement_actions(self):
        """Attempts to validate this policy would be processed by the webhook
        correctly. Raises if the policy is invalid."""
        found = False
        found_addon = False
        actions = self.split_enforcement_actions
        for entity in (Addon, UserProfile, Collection, Rating):
            entity_primary = filter_enforcement_actions(actions.primary, entity)
            if len(entity_primary) == 0:
                continue
            # check each entity type there is at most one primary enforcment action
            if len(entity_primary) > 1:
                raise ValidationError(
                    f'More than one primary enforcement action for {entity.__name__}'
                )
            if entity == Addon:
                found_addon = True
            found = True

        # check at least one entity type matches
        if (
            not found
            and self.status_in_cinder == self.POLICY_STATUSES.PUBLISHED
            and not self.children.exists()
        ):
            raise ValidationError(
                'No primary enforcement action found for any entity type'
            )
        # check follow-up enforcment actions are paired with addon primary actions only
        if (
            not found_addon
            and len(filter_enforcement_actions(actions.followup, Addon)) > 0
        ):
            raise ValidationError(
                'Follow-up enforcement actions exist without a primary Addon action'
            )


class ContentDecisionManager(ManagerBase):
    def awaiting_action(self):
        """Returns decisions that have not been actioned, i.e. do not have an
        action_date - and have not been overridden by a later decision. These decisions
        are held for a 2nd level approval.

        Note: the logic for whether a decison should be held, and not have an
        action_date, or be immediately actioned and have an action_date is determined
        per ContentAction - see `ContentAction.should_hold_action`.
        """
        return self.filter(action_date=None, overridden_by=None)


class ContentDecision(ModelBase):
    action = models.PositiveSmallIntegerField(choices=DECISION_ACTIONS.choices)
    cinder_id = models.CharField(max_length=36, default=None, null=True, unique=True)
    action_date = models.DateTimeField(null=True, db_column='date')
    reasoning = models.TextField(max_length=1000, blank=True)
    private_notes = models.TextField(max_length=1000, blank=True)
    policies = models.ManyToManyField(to='abuse.CinderPolicy')
    appeal_job = models.ForeignKey(
        to='abuse.CinderJob',
        null=True,
        on_delete=models.deletion.CASCADE,
        # Cinder also consolidates appeal jobs, so a single appeal can be an
        # appeal for multiple previous decisions (jobs).
        related_name='appealed_decisions',
    )
    cinder_job = models.ForeignKey(
        to=CinderJob,
        null=True,
        on_delete=models.SET_NULL,
        related_name='decisions',
    )
    override_of = models.OneToOneField(
        to='self',
        null=True,
        on_delete=models.SET_NULL,
        related_name='overridden_by',
    )
    reviewer_user = models.ForeignKey(
        UserProfile,
        null=True,
        on_delete=models.SET_NULL,
        related_name='decisions_made_by',
    )
    addon = models.ForeignKey(
        to=Addon,
        null=True,
        on_delete=models.deletion.SET_NULL,
        related_name='decisions_on',
    )
    target_versions = models.ManyToManyField(to=Version)
    user = models.ForeignKey(
        UserProfile, null=True, on_delete=models.SET_NULL, related_name='decisions_on'
    )
    rating = models.ForeignKey(
        Rating, null=True, on_delete=models.SET_NULL, related_name='decisions_on'
    )
    collection = models.ForeignKey(
        Collection, null=True, on_delete=models.SET_NULL, related_name='decisions_on'
    )
    activities = models.ManyToManyField(
        to='activity.ActivityLog', through='activity.ContentDecisionLog'
    )
    # The activity_log for the decision's primary action.
    action_activity = models.ForeignKey(
        'activity.ActivityLog',
        null=True,
        on_delete=models.SET_NULL,
        related_name='+',
    )
    # Any additional metadata we need to attach to this decision that doesn't warrant a
    # dedicated field
    metadata = models.JSONField(default=dict)
    POLICY_DYNAMIC_VALUES = 'policy-dynamic-values'
    from_job_queue = models.CharField(max_length=64, null=True)

    objects = ContentDecisionManager()

    class Meta:
        db_table = 'abuse_cinderdecision'
        constraints = [
            models.CheckConstraint(
                name='just_one_of_addon_user_rating_collection_must_be_set',
                # Decision is against...
                # an addon
                condition=models.Q(
                    addon__isnull=False,
                    user__isnull=True,
                    rating__isnull=True,
                    collection__isnull=True,
                )
                # or a user
                | models.Q(
                    addon__isnull=True,
                    user__isnull=False,
                    rating__isnull=True,
                    collection__isnull=True,
                )
                # or a rating
                | models.Q(
                    addon__isnull=True,
                    user__isnull=True,
                    rating__isnull=False,
                    collection__isnull=True,
                )
                # or a collection
                | models.Q(
                    addon__isnull=True,
                    user__isnull=True,
                    rating__isnull=True,
                    collection__isnull=False,
                ),
            ),
        ]

    def get_reference_id(self, short=True):
        if short and self.cinder_id:
            return self.cinder_id

        target = self.target
        target_class = target.__class__.__name__ if target else 'NoClass'
        fk_id = getattr(target, 'id', 'None')
        return (
            f'{target_class}#{fk_id}'
            if short
            else f'Decision "{self.cinder_id or ""}" for {target_class} #{fk_id}'
        )

    def __str__(self):
        return self.get_reference_id(short=False)

    @property
    def target(self):
        """Return the target of the decision (Addon, UserProfile...)."""
        if self.addon_id:
            return self.addon
        elif self.user_id:
            return self.user
        elif self.rating_id:
            return self.rating
        else:
            return self.collection

    def get_target_display(self):
        if self.addon_id:
            return self.addon.get_type_display()
        elif self.user_id:
            return _('User profile')
        else:
            return self.target.__class__.__name__

    @property
    def is_third_party_initiated(self):
        return bool(self.cinder_job and self.cinder_job.all_abuse_reports)

    @property
    def source(self):
        from .cinder import CinderAddonHandledByLegal

        if self.reviewer_user_id == settings.TASK_USER_ID:
            return DECISION_SOURCES.AUTOMATION
        elif self.reviewer_user_id:
            return DECISION_SOURCES.REVIEWER
        elif self.from_job_queue == CinderAddonHandledByLegal.queue:
            return DECISION_SOURCES.LEGAL
        elif self.from_job_queue is None:
            return DECISION_SOURCES.MANUAL
        else:
            return DECISION_SOURCES.TASKUS

    def get_overridden_decision(self):
        """Return the decision this one overrides (the most recent one in the
        override chain that was actually carried out), or None."""

        def find_overridden_decision(override_of):
            if not override_of:
                return None
            return (
                override_of
                if override_of.action_date
                else find_overridden_decision(override_of.override_of)
            )

        return find_overridden_decision(self.override_of)

    def get_action_helper(self):
        # Base case when it's a new decision, that wasn't an appeal: the action
        # helper always matches the (real) action of the decision. For overrides
        # the new action is applied normally; the *previous* action is reversed
        # separately in reverse_overridden_action() (reverse-then-apply).
        ContentActionClass = CONTENT_ACTION_FROM_DECISION_ACTION[self.action]
        skip_reporter_notify = False

        overridden_decision = self.get_overridden_decision()
        overridden_action = getattr(overridden_decision, 'action', None)
        appealed_action = (
            getattr(self.cinder_job.appealed_decisions.first(), 'action', None)
            if self.cinder_job
            else None
        )

        if appealed_action:
            # target appeal
            if appealed_action in DECISION_ACTIONS.REMOVING:
                if self.action in DECISION_ACTIONS.NON_OFFENDING:
                    # i.e. we've reversed our target takedown
                    ContentActionClass = ContentActionTargetAppealApprove
                elif self.action == appealed_action:
                    # i.e. we've not reversed our target takedown
                    ContentActionClass = ContentActionTargetAppealRemovalAffirmation
            # (a reporter appeal doesn't need any alternate ContentAction class)

        elif overridden_action and self.action == overridden_action:
            # An override that re-affirms the same action: no reversal will take
            # place (see reverse_overridden_action), we just re-apply it. We send
            # the same emails to the target but don't notify the reporter again.
            skip_reporter_notify = True

        cinder_action = ContentActionClass(decision=self)
        if skip_reporter_notify:
            cinder_action.reporter_template_path = None
            cinder_action.reporter_appeal_template_path = None
        return cinder_action

    def can_be_appealed(self, *, is_reporter, abuse_report=None):
        """
        Whether or not the decision can be appealed.
        """
        now = datetime.now()
        base_criteria = (
            self.action_date
            and self.action_date >= now - timedelta(days=APPEAL_EXPIRATION_DAYS)
            # Can never appeal an original decision that has been appealed and
            # for which we already have a new decision. In some cases the
            # appealed decision (new decision id) can be appealed by the author
            # though (see below).
            and not self.appealed_decision_already_made()
            # if a decision has been overriden, the appeal must be on the overide
            and not hasattr(self, 'overridden_by')
        )
        user_criteria = (
            # Reporters can appeal decisions if they have a report and that
            # report has no appeals yet (the decision itself might already be
            # appealed - it can have multiple reporters). Note that we're only
            # attaching the abuse report to the original job, not the appeal,
            # by design.
            (
                is_reporter
                and abuse_report
                and self.is_third_party_initiated
                and abuse_report.cinder_job == self.cinder_job
                and not hasattr(abuse_report, 'cinderappeal')
                and self.action in DECISION_ACTIONS.APPEALABLE_BY_REPORTER
            )
            or
            # Authors can appeal decisions not already appealed. Note that the
            # decision they are appealing might be a new decision following
            # an appeal from a reporter who disagreed with our initial decision
            # to keep the content up (always leaving a chance for the author
            # to be notified and appeal a decision against them, even if they
            # were not notified of an initial decision favorable to them).
            (
                not is_reporter
                and not self.appeal_job
                and self.action in DECISION_ACTIONS.APPEALABLE_BY_AUTHOR
                and (
                    # either not a decision on a job
                    not self.cinder_job
                    # or the job has no appealled decisions
                    # or the appealled decisions are not takedowns
                    or not self.cinder_job.appealed_decisions.filter(
                        action__in=DECISION_ACTIONS.APPEALABLE_BY_AUTHOR.values
                    )
                )
            )
        )
        return base_criteria and user_criteria

    def appealed_decision_already_made(self):
        """
        Whether or not an appeal was already made for this decision.
        """
        return bool(
            self.appeal_job_id
            and (decision := self.appeal_job.final_decision)
            and decision.cinder_id
        )

    @property
    def is_delayed(self):
        return self.action == DECISION_ACTIONS.AMO_REJECT_VERSION_WARNING_ADDON

    def appeal(self, *, abuse_report, appeal_text, user, is_reporter):
        appealer_entity = None
        if is_reporter:
            if not abuse_report:
                raise ImproperlyConfigured(
                    'ContentDecision.appeal() called with is_reporter=True without an '
                    'abuse_report'
                )
            if not user:
                appealer_entity = CinderJob.get_cinder_reporter(abuse_report)
        else:
            # If the appealer is not an original reporter, we have to provide
            # an authenticated user that is the author of the content.
            # User bans are a special case, since the user can't log in any
            # more at the time of the appeal, so we let that through using the
            # target of the job that banned them.
            if not user and self.action == DECISION_ACTIONS.AMO_BAN_USER:
                user = self.target
            if not isinstance(user, UserProfile):
                # If we still don't have a user at this point there is nothing
                # we can do, something was wrong in the call chain.
                raise ImproperlyConfigured(
                    'ContentDecision.appeal() called with is_reporter=False without '
                    'user'
                )
        if user:
            appealer_entity = CinderUser(user)

        resolvable_in_reviewer_tools = (
            not self.cinder_job or self.cinder_job.resolvable_in_reviewer_tools
        )
        if not self.can_be_appealed(is_reporter=is_reporter, abuse_report=abuse_report):
            raise CantBeAppealed
        is_content_review = (
            self.cinder_job.content_review
            if self.cinder_job
            else self.action == DECISION_ACTIONS.AMO_REJECT_LISTING_CONTENT
        )

        entity_helper = CinderJob.get_entity_helper(
            self.target,
            resolved_in_reviewer_tools=resolvable_in_reviewer_tools,
            is_content_review=is_content_review,
            addon_version_string=getattr(abuse_report, 'addon_version', None),
        )
        appeal_id = entity_helper.appeal(
            decision_cinder_id=self.cinder_id,
            appeal_text=appeal_text,
            appealer=appealer_entity,
        )
        with atomic():
            appeal_job, _ = CinderJob.objects.get_or_create(
                job_id=appeal_id,
                defaults={
                    'target_addon': self.addon,
                    'resolvable_in_reviewer_tools': resolvable_in_reviewer_tools,
                    'content_review': is_content_review,
                },
            )
            self.update(appeal_job=appeal_job)
            CinderAppeal.objects.create(
                text=appeal_text,
                decision=self,
                **({'reporter_report': abuse_report} if is_reporter else {}),
            )

    def report_to_cinder(self, entity_helper):
        """Report the decision to Cinder if:
        - not already reported, and
        - has an associated Job in Cinder, or not an action we skip reporting for.
        """
        if self.cinder_id:
            # We don't need to report the decision if it's already been reported
            return

        if (
            self.override_of
            or self.action not in DECISION_ACTIONS.SKIP_DECISION
            or self.cinder_job
        ):
            create_decision_kw = {
                'action': DECISION_ACTIONS(self.action).api_value,
                'reasoning': self.reasoning,
                'policy_uuids': list(
                    self.policies.published().values_list('uuid', flat=True)
                ),
            }

            def find_overridden_cinder_id(override_of):
                if not override_of:
                    return None
                return (
                    override_of.cinder_id
                    if override_of.cinder_id
                    else find_overridden_cinder_id(override_of.override_of)
                )

            overridden_cinder_id = find_overridden_cinder_id(self.override_of)

            if overridden_cinder_id:
                decision_cinder_id = entity_helper.create_override_decision(
                    decision_id=overridden_cinder_id, **create_decision_kw
                )
            # we don't create cinder decisions for approvals that aren't resolving a job
            elif self.cinder_job and self.cinder_job.job_id:
                decision_cinder_id = entity_helper.create_job_decision(
                    job_id=self.cinder_job.job_id, **create_decision_kw
                )
            else:
                decision_cinder_id = entity_helper.create_decision(**create_decision_kw)
            self.update(cinder_id=decision_cinder_id)

    def reverse_overridden_action(self):
        """When this decision overrides a previous one, reverse the effects of the
        overridden action (and its follow-up actions), if the new action is different"""
        overridden = self.get_overridden_decision()
        if not overridden:
            return None

        version_specific = self.action in DECISION_ACTIONS.VERSION_SPECIFIC
        if overridden.action != self.action or version_specific:
            OverriddenActionClass = CONTENT_ACTION_FROM_DECISION_ACTION[
                overridden.action
            ]
            log_entry = OverriddenActionClass.reverse_action(
                reversed_decision=overridden, new_decision=self
            )
        else:
            self.target_versions.set(overridden.target_versions.all())
            log_entry = None

        # Reverse any follow-up actions (e.g. delayed blocks) of the overridden
        # decision too.
        reversing_followup_actions = overridden.followup_actions.filter(
            action_date__isnull=False
        )
        # If the action is not version specific, and the follow-up action is the same as
        # the new action, we don't need to reverse it.
        if not version_specific:
            reversing_followup_actions = reversing_followup_actions.exclude(
                action__in=self.followup_actions.values_list('action', flat=True)
            )
        for followup in reversing_followup_actions:
            FollowUpActionClass = CONTENT_ACTION_FROM_DECISION_ACTION[followup.action]
            FollowUpActionClass.reverse_action(
                reversed_decision=followup.decision, new_decision=self
            )
        return log_entry

    def execute_action(self, *, release_hold=False, extra_details=None):
        """Execute the action for the decision, if not already carried out.
        The action may be held for 2nd level approval.
        If the action has been carried out, notify interested parties"""
        action_helper = self.get_action_helper()
        log_entry = None
        if not self.action_date:
            if release_hold or not action_helper.should_hold_action():
                # We set the action_date because .can_be_appealed depends on it
                self.action_date = datetime.now()
                # If this decision overrides a previous one, reverse the previous
                # action first, then apply the new action below.
                self.reverse_overridden_action()
                log_entry = self.action_activity = action_helper.process_action(
                    release_hold=release_hold, extra_details=extra_details
                )
                if (
                    not log_entry
                    and not self.activities.exists()
                    and action_helper.get_owners()
                ):
                    # If there was no action taken (e.g. the content was already
                    # removed, so the action was a no-op) we still need to log that the
                    # decision was created so there is a record in the reviewer tools
                    # history, and we can send out an accurate email with policy text,
                    # etc.
                    # Limit this to actions when owners should be notified though
                    if not self.target_versions.exists() and (
                        addon_version := getattr(action_helper, 'addon_version', None)
                    ):
                        # If there was no action, there is likely no target_versions
                        # either (unless it was an override), so we provide a version to
                        # associate it with, so it's visible in the review history.
                        extra_details = extra_details or {}
                        self.action_activity = action_helper.log_action(
                            amo.LOG.DECISION_CREATED,
                            addon_version,
                            extra_details=extra_details
                            | {'versions': [addon_version.version]},
                        )
                    else:
                        self.action_activity = action_helper.log_action(
                            amo.LOG.DECISION_CREATED, extra_details=extra_details
                        )
                # But only save it afterwards in case process_action failed
                self.save(update_fields=('action_date', 'action_activity'))
            else:
                log_entry = action_helper.hold_action()
                action_helper.notify_2nd_level_approvers()

        if self.action_date:
            for followup in self.followup_actions.filter(action_date__isnull=True):
                followup.execute_action()

        if self.cinder_job and self.addon_id:
            if self.action_date:
                if self.is_delayed:
                    self.cinder_job.pending_rejections.add(
                        *VersionReviewerFlags.objects.filter(
                            version__in=self.target_versions.all()
                        )
                    )
                else:
                    self.cinder_job.pending_rejections.clear()
            self.cinder_job.clear_needs_human_review_flags()
        return log_entry

    def requeue_held_action(self, *, user, notes):
        # requeuing only works for addons
        assert self.addon is not None
        if self.cinder_job and not self.cinder_job.resolvable_in_reviewer_tools:
            # if the decision is part of a job, claim it for the reviewer tools
            self.cinder_job.update(resolvable_in_reviewer_tools=True)
        ContentDecision.objects.create(
            addon=self.addon,
            action=DECISION_ACTIONS.AMO_REQUEUE,
            reviewer_user=user,
            override_of=self,
            action_date=datetime.now(),
            private_notes=notes,
            cinder_job=self.cinder_job,
        )
        is_content_review = self.action == DECISION_ACTIONS.AMO_REJECT_LISTING_CONTENT

        entity_helper = CinderJob.get_entity_helper(
            self.target,
            resolved_in_reviewer_tools=True,
            is_content_review=is_content_review,
        )
        if not is_content_review:
            entity_helper.flag_for_human_review(
                versions=self.target_versions.all(),
                appeal=self.cinder_job.is_appeal if self.cinder_job else False,
                second_level=True,
                notes=notes,
            )

    def send_notifications(self, *, notify_owners=True):
        from olympia.activity.models import AttachmentLog

        if not self.action_date:
            return

        action_helper = self.get_action_helper()

        if self.cinder_job:
            self.cinder_job.notify_reporters(action_helper)

        if not notify_owners:
            return

        log_entry = (
            # if there was a log for the primary action, use that.
            self.action_activity
            # otherwise fallback to any activity to send the email
            # (e.g. an override that reverted content, but nothing else)
            or self.activities.exclude(
                action=amo.LOG.REVIEWER_PRIVATE_COMMENT.id
            ).last()  # oldest
        )
        if self.addon_id:
            details = (log_entry and log_entry.details) or {}
            is_auto_approval = (
                self.action == DECISION_ACTIONS.AMO_APPROVE_VERSION
                and not details.get('human_review', True)
            )
            version_numbers = self.target_versions.values_list(
                'version', flat=True
            ).order_by('pk')
            is_addon_enabled = not (
                details.get('is_addon_being_disabled') or self.addon.is_disabled
            )
            has_attachment = AttachmentLog.objects.filter(
                activity_log__contentdecisionlog__decision=self
            ).exists()
            extra_context = {
                'auto_approval': is_auto_approval,
                'delayed_rejection_days': details.get('delayed_rejection_days'),
                'details': details,
                'is_addon_being_blocked': details.get('is_addon_being_blocked'),
                'is_addon_enabled': is_addon_enabled,
                'version_list': ', '.join(version_numbers),
                'has_attachment': has_attachment,
                'dev_url': absolutify(self.target.get_dev_url('versions')),
                # If we expanded the reason/policy text into notes in the reviewer tools
                # we wouldn't have set this key in details - so the default is what we
                # want: we don't want to duplicate it as policies too;
                # otherwise it will already contain policy_text from
                # ContentAction.log_action, so we don't need to do it again.
                'policy_texts': details.get('policy_texts', []),
            }
        else:
            extra_context = {}

        action_helper.notify_owners(
            log_entry_id=getattr(log_entry, 'id', None), extra_context=extra_context
        )

    def get_target_review_url(self):
        return reverse('reviewers.decision_review', kwargs={'decision_id': self.id})

    def get_target_name(self):
        return str(
            _('"{}" for {}').format(self.rating, self.rating.addon.name)
            if self.rating
            else getattr(self.target, 'name', self.target)
        )

    @property
    def has_policy_text_in_comments(self):
        # ContentDecision created from Cinder doesn't set reviewer_user;
        # POLICY_DYNAMIC_VALUES was previously not saved in metadata in the reviewer
        # tools.
        return (
            bool(self.reviewer_user) and self.POLICY_DYNAMIC_VALUES not in self.metadata
        )

    def get_policy_texts(self):
        return CinderPolicy.get_full_texts(
            self.policies.all(),
            values=self.metadata.get(self.POLICY_DYNAMIC_VALUES, {}),
        )


class ContentDecisionFollowupAction(ModelBase):
    decision = models.ForeignKey(
        to=ContentDecision, on_delete=models.CASCADE, related_name='followup_actions'
    )
    action = models.PositiveSmallIntegerField(choices=DECISION_ACTIONS.choices)
    action_date = models.DateTimeField(null=True, db_column='date')

    def execute_action(self):
        log_entry = None
        if not self.action_date:
            self.action_date = datetime.now()
            ContentActionClass = CONTENT_ACTION_FROM_DECISION_ACTION[self.action]
            action_helper = ContentActionClass(decision=self.decision, followup=self)
            log_entry = action_helper.process_action()
            # But only save it afterwards in case process_action failed
            self.save(update_fields=('action_date',))

        return log_entry

    @property
    def description_with_eta(self):
        ContentActionClass = CONTENT_ACTION_FROM_DECISION_ACTION[self.action]
        description = ContentActionClass.description
        if delay_days := getattr(ContentActionClass, 'delay_days', None):
            start = date.today() if not self.action_date else self.action_date.date()
            description += f', on {start + timedelta(days=delay_days)}'
        return description

    def send_notifications(self):
        ContentActionClass = CONTENT_ACTION_FROM_DECISION_ACTION[self.action]
        ContentActionClass(decision=self.decision, followup=self).notify_owners()


class CinderAppeal(ModelBase):
    text = models.TextField(blank=False, help_text='The content of the appeal.')
    decision = models.ForeignKey(
        to=ContentDecision, on_delete=models.CASCADE, related_name='appeals'
    )
    reporter_report = models.OneToOneField(
        to=AbuseReport, on_delete=models.CASCADE, null=True
    )


class CinderQueueMove(ModelBase):
    cinder_job = models.ForeignKey(
        to=CinderJob, on_delete=models.CASCADE, related_name='queue_moves'
    )
    notes = models.TextField(max_length=1000, blank=True)
    to_queue = models.CharField(max_length=128)


class ContentDecisionRestriction(ModelBase):
    decision = models.ForeignKey(
        to=ContentDecision, on_delete=models.CASCADE, related_name='restrictions'
    )
    user_restriction = models.ForeignKey(
        to='users.EmailUserRestriction', on_delete=models.CASCADE, null=True
    )
    ip_restriction = models.ForeignKey(
        to='users.IPNetworkUserRestriction', on_delete=models.CASCADE, null=True
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(user_restriction__isnull=False) & Q(ip_restriction__isnull=True)
                    | Q(user_restriction__isnull=True) & Q(ip_restriction__isnull=False)
                ),
                name='user_or_ip_restriction',
            )
        ]
