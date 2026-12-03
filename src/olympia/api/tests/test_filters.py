from rest_framework.request import Request
from rest_framework.test import APIRequestFactory

from olympia.addons.models import Addon
from olympia.amo.tests import TestCase
from olympia.api.filters import OrderingAliasFilter


class FakeView:
    ordering_fields = ('average_daily_users', 'id')
    ordering = ('id',)

    def __init__(self):
        # remove_invalid_fields() mutates these, so use fresh copies per view.
        self.ordering_field_aliases = {'adu': 'average_daily_users'}


class TestOrderingAliasFilter(TestCase):
    def order_by(self, params, view=None):
        request = Request(APIRequestFactory().get('/', params))
        queryset = OrderingAliasFilter().filter_queryset(
            request, Addon.objects.all(), view or FakeView()
        )
        return queryset.query.order_by

    def test_adds_pk_tiebreaker_descending(self):
        assert self.order_by({'sort': '-adu'}) == ('-average_daily_users', '-pk')

    def test_adds_pk_tiebreaker_ascending(self):
        assert self.order_by({'sort': 'adu'}) == ('average_daily_users', 'pk')

    def test_follows_direction_of_last_field(self):
        assert self.order_by({'sort': '-adu,average_daily_users'}) == (
            '-average_daily_users',
            'average_daily_users',
            'pk',
        )

    def test_no_tiebreaker_when_ordering_includes_id(self):
        assert self.order_by({'sort': '-id'}) == ('-id',)
        assert self.order_by({'sort': 'adu,id'}) == ('average_daily_users', 'id')

    def test_default_ordering_with_id_is_unchanged(self):
        assert self.order_by({}) == ('id',)

    def test_default_ordering_gets_tiebreaker(self):
        view = FakeView()
        view.ordering = ('-average_daily_users',)
        assert self.order_by({}, view=view) == ('-average_daily_users', '-pk')

    def test_add_tiebreaker(self):
        tiebreaker = OrderingAliasFilter().add_tiebreaker
        assert tiebreaker(()) == ()
        assert tiebreaker(None) is None
        assert tiebreaker(['-created']) == ('-created', '-pk')
        assert tiebreaker(['created', '-pk']) == ['created', '-pk']
        # A related field's id is not the primary key of the queryset.
        assert tiebreaker(['version__id']) == ('version__id', 'pk')
