from django.conf import settings
from django.db import models
from django.http import QueryDict
from django.utils.encoding import python_2_unicode_compatible
from django.utils.html import conditional_escape, format_html
from django.utils.translation import gettext

import six

from olympia import amo
from olympia.addons.models import Addon
from olympia.amo.models import ModelBase
from olympia.amo.templatetags.jinja_helpers import absolutify


@python_2_unicode_compatible
class DiscoveryItem(ModelBase):
    addon = models.OneToOneField(
        Addon, on_delete=models.CASCADE,
        help_text='Add-on id this item will point to (If you do not know the '
                  'id, paste the slug instead and it will be transformed '
                  'automatically for you. If you have access to the add-on '
                  'admin page, you can use the magnifying glass to see '
                  'all available add-ons.')
    custom_addon_name = models.CharField(
        max_length=255, blank=True,
        help_text='Custom add-on name, if needed for space constraints. '
                  'Will be used in the heading if present, but will '
                  '<strong>not</strong> be translated.')
    custom_heading = models.CharField(
        max_length=255, blank=True,
        help_text='Short text used in the header. Can contain the following '
                  'special tags: {start_sub_heading}, {addon_name}, '
                  '{end_sub_heading}. Will be translated.')
    custom_description = models.TextField(
        blank=True, help_text='Longer text used to describe an add-on. Should '
                              'not contain any HTML or special tags. Will be '
                              'translated.')
    position = models.PositiveSmallIntegerField(
        default=0, blank=True, db_index=True,
        help_text='Position in the discovery pane, the lower the number, the '
                  'higher the item will appear in the page. If left blank or '
                  'if the value is 0, the item will not appear unless part of '
                  'telemetry-aware recommendations.')
    position_china = models.PositiveSmallIntegerField(
        default=0, blank=True, db_index=True,
        help_text='Position in the discovery pane in China '
                  '(See position field above).')
    # FIXME: There might still be issues with how the test_olympia database is being setup.
    position_override = models.PositiveSmallIntegerField(
        default=0, blank=True, db_index=True,
        help_text='Position in the discovery pane when telemetry-aware '
                  'recommendations are on but we want to override them.'
                  '(See position field above).')

    def __str__(self):
        return six.text_type(self.addon)

    def build_querystring(self):
        qs = QueryDict(mutable=True)
        qs.update({
            'utm_source': 'discovery.%s' % settings.DOMAIN,
            'utm_medium': 'firefox-browser',
            'utm_content': 'discopane-entry-link',
            'src': 'api',
        })
        return qs.urlencode()

    @property
    def _heading_addon_name(self):
        return six.text_type(self.custom_addon_name or self.addon.name)

    @property
    def heading(self):
        """
        Return item heading (translated, including HTML) ready to be returned
        by the disco pane API.
        """
        addon_name = self._heading_addon_name
        authors = u', '.join(
            author.name for author in self.addon.listed_authors)
        url = absolutify(self.addon.get_url_path())

        # addons-frontend will add target and rel attributes to the <a> link.
        # Note: The translated "by" in the middle of both strings is
        # unfortunate, but the full strings are too opaque/dangerous to be
        # handled by translators, since they are just HTML and parameters.
        if self.custom_heading:
            addon_link = format_html(
                # The query string should not be encoded twice, so we add it to
                # the template first, via '%'.
                u'<a href="{0}?%(query)s">{1} {2} {3}</a>' % {
                    'query': self.build_querystring()},
                url, addon_name, gettext('by'), authors)

            value = conditional_escape(gettext(self.custom_heading)).replace(
                '{start_sub_heading}', '<span>').replace(
                '{end_sub_heading}', '</span>').replace(
                '{addon_name}', addon_link)
        else:
            value = format_html(
                # The query string should not be encoded twice, so we add it to
                # the template first, via '%'.
                '{0} <span>{1} <a href="{2}?%(query)s">{3}</a></span>' % {
                    'query': self.build_querystring()},
                addon_name, gettext('by'), url, authors)
        return value

    @property
    def heading_text(self):
        addon_name = self._heading_addon_name
        if not self.custom_heading:
            return addon_name
        return (gettext(self.custom_heading)
                .replace('{start_sub_heading}', '')
                .replace('{end_sub_heading}', '')
                .replace('{addon_name}', addon_name))

    @property
    def description(self):
        """
        Return item description (translated, including HTML) ready to be
        returned by the disco pane API.
        """
        value = self.description_text
        return format_html(
            u'<blockquote>{}</blockquote>', value) if value else value

    @property
    def description_text(self):
        if self.custom_description:
            return gettext(self.custom_description)
        addon = self.addon
        if addon.type == amo.ADDON_EXTENSION and addon.summary:
            return addon.summary
        if addon.type == amo.ADDON_PERSONA and addon.description:
            return addon.description
        return u''
