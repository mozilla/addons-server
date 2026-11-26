from datetime import date, timedelta

from django.core.management.base import BaseCommand

import olympia.core.logger
from olympia.abuse.models import ContentDecision, ContentDecisionRestriction
from olympia.constants.abuse import DECISION_ACTIONS
from olympia.scanners.models import ScannerRule
from olympia.users.models import (
    RESTRICTION_TYPES,
    EmailUserRestriction,
    IPNetworkUserRestriction,
)


class Command(BaseCommand):
    log = olympia.core.logger.getLogger('z.abuse')

    reason_pattern = (
        'Automatically added because of a match by rule '
        '"{rule}" on Addon {addon_pk} Version {version_pk}.'
    )
    date_cutoff = date(2026, 1, 1)
    # Restrictions are created pretty much at the same time as action_date.
    restriction_window = timedelta(minutes=5)

    def handle(self, *args, **options):
        # Block decisions caused by a scanner match that don't have any
        # ContentDecisionRestriction linked to them yet.
        decisions = list(
            ContentDecision.objects.filter(
                action_date__gte=self.date_cutoff,
                action=DECISION_ACTIONS.AMO_BLOCK_ADDON,
                metadata__scanner_match_rule__isnull=False,
                metadata__scanner_match_version__isnull=False,
                restrictions__isnull=True,
            ).distinct()
        )

        email_ur_qs = EmailUserRestriction.objects.filter(
            created__gte=self.date_cutoff,
            restriction_type=RESTRICTION_TYPES.ADDON_SUBMISSION,
            contentdecisionrestriction__isnull=True,
        )
        ip_ur_qs = IPNetworkUserRestriction.objects.filter(
            created__gte=self.date_cutoff,
            restriction_type=RESTRICTION_TYPES.ADDON_SUBMISSION,
            contentdecisionrestriction__isnull=True,
        )
        # Cache rule pk -> str(rule)[:150] (the value used when building the
        # restriction reason).
        rule_strings = {
            rule.pk: str(rule)[:150]
            for rule in ScannerRule.objects.filter(
                pk__in={
                    decision.metadata['scanner_match_rule'] for decision in decisions
                }
            )
        }
        created_count = 0
        for decision in decisions:
            rule_string = rule_strings.get(decision.metadata['scanner_match_rule'])
            if not rule_string:
                continue

            reason = self.reason_pattern.format(
                rule=rule_string,
                addon_pk=decision.addon_id,
                version_pk=decision.metadata['scanner_match_version'],
            )
            window = (
                decision.action_date - self.restriction_window,
                decision.action_date + self.restriction_window,
            )

            # All the restrictions share the same reason.
            links = [
                *(
                    ContentDecisionRestriction(decision=decision, user_restriction=ur)
                    for ur in email_ur_qs.filter(reason=reason, created__range=window)
                ),
                *(
                    ContentDecisionRestriction(decision=decision, ip_restriction=ipr)
                    for ipr in ip_ur_qs.filter(reason=reason, created__range=window)
                ),
            ]
            ContentDecisionRestriction.objects.bulk_create(links)
            created_count += len(links)

        self.log.info('Created %s ContentDecisionRestriction object(s)', created_count)
