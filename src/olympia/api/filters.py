from rest_framework.filters import OrderingFilter


class OrderingAliasFilter(OrderingFilter):
    """Overload the standard OrderingFilter filter with support for having more
    friendly sort parameters.

    Configure by setting ordering_field_aliases = {'alias': 'field', ...} on
    your view.

    The primary key is always added as a final tiebreaker unless the ordering
    already includes it, so that the ordering is total and paginated results
    don't skip or repeat rows that share the same value for the sort field."""

    def remove_invalid_fields(self, queryset, fields, view, request):
        def neg(string):
            return string[1:] if string.startswith('-') else f'-{string}'

        aliases = getattr(view, 'ordering_field_aliases', {})
        # Add to view.ordering_fields
        view.ordering_fields = getattr(view, 'ordering_fields', ()) + tuple(
            aliases.values()
        )
        # Account for desc and asc sorting
        aliases.update({neg(alias): neg(field) for (alias, field) in aliases.items()})
        # Replace field aliases with their actual field names.
        fields = [aliases.get(field, field) for field in fields]
        out = super().remove_invalid_fields(queryset, fields, view, request)
        return out

    def add_tiebreaker(self, ordering):
        """Append the primary key to `ordering` unless it already contains it,
        using the same direction as the last field."""
        if not ordering:
            return ordering
        if any(field.lstrip('-') in ('pk', 'id') for field in ordering):
            return ordering
        tiebreaker = '-pk' if ordering[-1].startswith('-') else 'pk'
        return (*ordering, tiebreaker)

    def filter_queryset(self, request, queryset, view):
        # The tiebreaker is added here rather than in get_ordering(), because
        # subclasses use get_ordering() to inspect what the client asked for.
        ordering = self.add_tiebreaker(self.get_ordering(request, queryset, view))
        if ordering:
            return queryset.order_by(*ordering)
        return queryset
