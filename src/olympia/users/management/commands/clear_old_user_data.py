from datetime import datetime, timedelta

from django.core.management.base import BaseCommand
from django.db.models import Q
from django.db.transaction import atomic

import waffle

import olympia.core.logger
from olympia import amo
from olympia.activity.models import IPLog
from olympia.addons.models import Addon, AddonUser
from olympia.addons.tasks import delete_addons
from olympia.users.models import UserProfile, UserRestrictionHistory


log = olympia.core.logger.getLogger('z.users')


class Command(BaseCommand):
    help = (
        'Clear user data on addon developers deleted more than 7 years ago, '
        'and non addon-developers after 24 hours'
    )
    profile_clear = {
        'last_login_ip': '',
        'email': None,
        'fxa_id': None,
    }

    def get_users(self):
        one_day_ago = datetime.now() - timedelta(days=1)
        seven_years_ago = datetime.now() - timedelta(days=365 * 7)

        seven_year_q = Q(modified__lt=seven_years_ago)
        one_day_q = Q(modified__lt=one_day_ago, addons=None, banned=None)
        user_qs = UserProfile.objects.filter(seven_year_q | one_day_q, deleted=True)
        return user_qs.values_list('id', flat=True).distinct()

    def get_users_to_clear(self):
        return self.get_users().filter(~Q(**self.profile_clear))

    def get_addonusers_for_addon_delete(self):
        return AddonUser.objects.filter(user_id__in=self.get_users())

    def handle(self, *args, **options):
        user_ids = list(self.get_users_to_clear())

        with atomic():
            log.info(
                'Clearing %s for %d users', self.profile_clear.keys(), len(user_ids)
            )
            UserProfile.objects.filter(id__in=user_ids).update(**self.profile_clear)

            UserRestrictionHistory.objects.filter(user_id__in=user_ids).update(
                ip_address='', last_login_ip=''
            )

            # IPLog is only useful to link between an ip and an activity log, so we
            # can delete any IPLog pointing to an activity belonging to one of the
            # users we want to clear the data for.
            IPLog.objects.filter(activity_log__user_id__in=user_ids).delete()

        if waffle.switch_is_active('enable-addons-hard-deletion'):
            addons_qs = Addon.unfiltered.filter(
                status__in=(amo.STATUS_DELETED, amo.STATUS_DISABLED),
                addonuser__in=self.get_addonusers_for_addon_delete(),
            )
            if addon_ids := list(addons_qs.values_list('id', flat=True)):
                delete_addons.delay(addon_ids, with_deleted=True)
