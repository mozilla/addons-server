import re
import uuid

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q

from elasticsearch.exceptions import NotFoundError

from olympia import amo
from olympia.addons.indexers import AddonIndexer, create_new_index
from olympia.addons.models import Addon
from olympia.addons.tasks import index_addons
from olympia.amo.search import get_es
from olympia.amo.utils import chunked
from olympia.core.logger import getLogger
from olympia.lib.es.utils import timestamp_index


log = getLogger('z.elasticsearch')


class Command(BaseCommand):
    help = 'Initialize the public catalog on the dedicated stage search domain.'

    def add_arguments(self, parser):
        parser.add_argument('--rebuild', action='store_true',
                            help='Rebuild the catalog after draining the old worker.')

    def handle(self, *args, **options):
        endpoint = getattr(settings, 'STAGE_SEARCH_URL', '')
        alias = AddonIndexer.get_index_alias()
        if (settings.ENV != 'tbstage' or alias != 'addons_tbstage' or
                settings.ES_HOSTS != [endpoint] or
                settings.ENABLE_ADDON_STATS_INDEX or not re.fullmatch(
                    r'https://vpc-atn-stage-search-[a-z0-9]+\.us-west-2\.es\.amazonaws\.com',
                    endpoint)):
            raise CommandError('Expected the dedicated stage search domain.')

        es = get_es()
        try:
            previous = es.indices.get_alias(name=alias)
        except NotFoundError:
            previous = {}
        if previous and not options['rebuild']:
            if not es.count(index=alias)['count']:
                raise CommandError('The stage search catalog alias is empty.')
            self.stdout.write('The stage search catalog is already initialized.')
            return

        # The theme search page deliberately shows static themes across applications.
        add_ons = (Addon.objects.public()
                   .filter(Q(type=amo.ADDON_STATICTHEME) |
                           Q(appsupport__app__in=[amo.THUNDERBIRD.id, amo.SEAMONKEY.id]))
                   .order_by('pk').values_list('pk', flat=True).distinct())
        ids = list(add_ons)
        if not ids:
            raise CommandError('No public add-ons were found in the stage database.')

        prefix = '{}-bootstrap'.format(alias)
        # A stopped ECS task cannot clean up. Reclaim its unpublished indexes on retry.
        for index, metadata in es.indices.get(index=prefix + '-*', ignore=404).items():
            if index.startswith(prefix + '-') and index not in previous and not metadata['aliases']:
                es.indices.delete(index=index, ignore=404)

        index = '{}-{}'.format(timestamp_index(prefix), uuid.uuid4().hex[:8])
        try:
            create_new_index(index)
            self.stdout.write('Indexing {} public add-ons into {}.'.format(len(ids), index))
            for batch in chunked(ids, 100):
                index_addons(batch, index=index)

            es.indices.refresh(index=index)
            count = es.count(index=index)['count']
            if count != len(ids):
                raise CommandError('Stage catalog is incomplete ({}/{}).'.format(count, len(ids)))

            actions = [{'remove': {'index': prefix + '-*', 'alias': alias}}]
            actions.extend({'remove': {'index': old, 'alias': alias}}
                           for old in previous if not old.startswith(prefix + '-'))
            actions.append({'add': {'index': index, 'alias': alias}})
            es.indices.update_aliases(body={'actions': actions})
        except Exception:
            try:
                # Alias publication may have committed before a client timeout.
                if not es.indices.exists_alias(index=index, name=alias):
                    es.indices.delete(index=index, ignore=404)
            except Exception:
                log.exception('Could not remove the unpublished stage index %s', index)
            raise

        for old in previous:
            if old.startswith(prefix + '-'):
                es.indices.delete(index=old, ignore=404)
        self.stdout.write('Initialized {} with {} add-ons.'.format(alias, count))
