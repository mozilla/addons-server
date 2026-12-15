import json
import os
import zipfile
from datetime import datetime, timedelta
from unittest import mock
from urllib.parse import quote, urlencode

from django.conf import settings
from django.core import mail
from django.http import HttpResponseNotAllowed
from django.template import defaultfilters
from django.test import RequestFactory, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_str
from django.utils.translation import trim_whitespace

import markupsafe
import pytest
import responses
import time_machine
from pyquery import PyQuery as pq
from waffle.testutils import override_flag, override_switch

from olympia import amo, core
from olympia.accounts.utils import fxa_login_url
from olympia.activity.models import GENERIC_USER_NAME, ActivityLog
from olympia.addons.models import Addon, AddonApprovalsCounter, AddonCategory, AddonUser
from olympia.amo.templatetags.jinja_helpers import (
    format_date,
    url as url_reverse,
    urlparams,
)
from olympia.amo.tests import (
    APITestClientSessionID,
    TestCase,
    addon_factory,
    get_random_ip,
    reverse_ns,
    user_factory,
    version_factory,
)
from olympia.amo.tests.test_helpers import get_image_path
from olympia.api.models import SYMMETRIC_JWT_TYPE, APIKey, APIKeyConfirmation
from olympia.applications.models import AppVersion
from olympia.devhub.decorators import dev_required
from olympia.devhub.forms import APIKeyForm, SupportForm
from olympia.devhub.models import BlogPost, SurveyResponse
from olympia.devhub.tasks import validate
from olympia.devhub.views import (
    DeveloperAgreementView,
    get_next_version_number,
    serve_pinguino,
)
from olympia.files.models import FileUpload
from olympia.files.tests.test_models import UploadMixin
from olympia.ratings.models import Rating
from olympia.translations.models import Translation, delete_translation
from olympia.users.models import (
    IPNetworkUserRestriction,
    SuppressedEmail,
    SuppressedEmailVerification,
    UserProfile,
)
from olympia.users.tests.test_views import UserViewBase
from olympia.versions.models import Version, VersionPreview
from olympia.zadmin.models import set_config


class HubTest(TestCase):
    fixtures = ['base/addon_3615', 'base/users']

    def setUp(self):
        super().setUp()
        self.url = reverse('devhub.index')
        self.client.force_login(UserProfile.objects.get(email='regular@mozilla.com'))
        assert self.client.get(self.url).status_code == 200
        self.user_profile = UserProfile.objects.get(id=999)
        not_their_addon = addon_factory(users=[user_factory()])
        AddonUser.unfiltered.create(
            addon=not_their_addon, user=self.user_profile, role=amo.AUTHOR_ROLE_DELETED
        )

    def clone_addon(self, num, addon_id=3615):
        addons = []
        source = Addon.objects.get(id=addon_id)
        for i in range(num):
            data = {
                'type': source.type,
                'status': source.status,
                'name': f'cloned-addon-{addon_id}-{i}',
                'users': [self.user_profile],
            }
            addons.append(addon_factory(**data))
        return addons


class TestDashboard(HubTest):
    def setUp(self):
        super().setUp()
        self.url = reverse('devhub.addons')
        self.themes_url = reverse('devhub.themes')
        assert self.client.get(self.url).status_code == 200
        self.addon = Addon.objects.get(pk=3615)
        self.addon.addonuser_set.create(user=self.user_profile)

    def test_addons_layout(self):
        doc = pq(self.client.get(self.url).content)
        assert doc('title').text() == (
            'Manage My Submissions :: Developer Hub :: Add-ons for Firefox'
        )
        assert doc('.Footer-links').length == 6
        assert doc('.Footer-copyright').length == 1

    def get_action_links(self, addon_id):
        response = self.client.get(self.url)
        doc = pq(response.content)
        selector = '.item[data-addonid="%s"] .item-actions li > a' % addon_id
        links = [a.text.strip() for a in doc(selector)]
        return links

    def test_no_addons(self):
        """Check that no add-ons are displayed for this user."""
        response = self.client.get(self.url)
        doc = pq(response.content)
        assert doc('.item item').length == 0

    def test_addon_pagination(self):
        """Check that the correct info. is displayed for each add-on:
        namely, that add-ons are paginated at 10 items per page, and that
        when there is more than one page, the 'Sort by' header and pagination
        footer appear.

        """
        # Create 10 add-ons.  We going to make the existing one from the setUp
        # and a static theme which shouldn't show up as an addon in this list.
        addons = self.clone_addon(10)
        self.addon.update(type=amo.ADDON_STATICTHEME)
        response = self.client.get(self.url)
        doc = pq(response.content)
        assert len(doc('.item .item-info')) == 10
        assert len(doc('.item .info.extension')) == 10
        assert doc('ol.pagination').length == 0
        for addon in addons:
            assert addon.get_icon_url(64) in doc('.item .info h3 a').html()

        # Create 5 add-ons -have to change self.addon back to clone extensions.
        self.addon.update(type=amo.ADDON_EXTENSION)
        self.clone_addon(5)
        self.addon.update(type=amo.ADDON_STATICTHEME)
        response = self.client.get(self.url, {'page': 2})
        doc = pq(response.content)
        assert len(doc('.item .item-info')) == 5
        assert doc('ol.pagination').length == 1

    def test_themes(self):
        """Check themes show on dashboard."""
        # Create 2 themes.
        staticthemes = []
        for _x in range(2):
            addon = addon_factory(type=amo.ADDON_STATICTHEME, users=[self.user_profile])
            VersionPreview.objects.create(version=addon.current_version)
            staticthemes.append(addon)
        response = self.client.get(self.themes_url)
        doc = pq(response.content)
        assert len(doc('.item .item-info')) == 2
        assert len(doc('.item .info.statictheme')) == 2
        for addon in staticthemes:
            assert addon.current_previews[0].thumbnail_url in [
                img.attrib['src'] for img in doc('.info.statictheme h3 img')
            ]

    def test_show_hide_statistics_and_new_version_for_disabled(self):
        # Not disabled: show statistics and new version links.
        self.addon.update(disabled_by_user=False)
        links = self.get_action_links(self.addon.pk)
        assert 'Statistics' in links, 'Unexpected: %r' % links
        assert 'New Version' in links, 'Unexpected: %r' % links

        # Disabled (user): don't hide new version link (they can submit unlisted).
        self.addon.update(disabled_by_user=True)
        links = self.get_action_links(self.addon.pk)
        assert 'New Version' in links, 'Unexpected: %r' % links

        # Disabled (admin): hide statistics and new version links.
        self.addon.update(disabled_by_user=False, status=amo.STATUS_DISABLED)
        links = self.get_action_links(self.addon.pk)
        assert 'Statistics' not in links, 'Unexpected: %r' % links
        assert 'New Version' not in links, 'Unexpected: %r' % links

    def test_public_addon(self):
        assert self.addon.status == amo.STATUS_APPROVED
        doc = pq(self.client.get(self.url).content)
        item = doc('.item[data-addonid="%s"]' % self.addon.id)
        assert item.find('h3 a').attr('href') == self.addon.get_dev_url()
        assert item.find('p.downloads'), 'Expected weekly downloads'
        assert item.find('p.users'), 'Expected ADU'
        assert item.find('.item-details'), 'Expected item details'
        assert not item.find('p.incomplete'), (
            'Unexpected message about incomplete add-on'
        )

        appver = self.addon.current_version.apps.all()[0]
        appver.delete()

    def test_dev_news(self):
        for i in range(7):
            bp = BlogPost(
                title='hi %s' % i,
                date_posted=datetime.now() - timedelta(days=i),
            )
            bp.save()
        response = self.client.get(self.url)
        doc = pq(response.content)

        assert doc('.blog-posts').length == 1
        assert doc('.blog-posts li').length == 5
        assert doc('.blog-posts li a').eq(0).text() == 'hi 0'
        assert doc('.blog-posts li a').eq(4).text() == 'hi 4'

    def test_dev_news_xss(self):
        BlogPost.objects.create(
            title='<script>alert(42)</script>', date_posted=datetime.now()
        )
        response = self.client.get(self.url)
        doc = pq(response.content)

        assert doc('.blog-posts').length == 1
        assert doc('.blog-posts li').length == 1
        assert doc('.blog-posts li a').eq(0).text() == '<script>alert(42)</script>'
        assert b'<script>alert(42)</script>' not in response.content

    def test_sort_created_filter(self):
        response = self.client.get(self.url + '?sort=created')
        doc = pq(response.content)
        assert doc('.item-details').length == 1
        elm = doc('.item-details .date-created')
        assert elm.length == 1
        assert elm.remove('strong').text() == (format_date(self.addon.created))

    def test_sort_updated_filter(self):
        response = self.client.get(self.url)
        doc = pq(response.content)
        assert doc('.item-details').length == 1
        elm = doc('.item-details .date-updated')
        assert elm.length == 1
        assert elm.remove('strong').text() == (
            trim_whitespace(format_date(self.addon.last_updated))
        )

    def test_purely_unlisted_addon_are_not_shown_as_incomplete(self):
        self.change_channel_for_addon(self.addon, amo.CHANNEL_UNLISTED)
        assert self.addon.has_complete_metadata()

        response = self.client.get(self.url)
        doc = pq(response.content)
        # It should not be considered incomplete despite having STATUS_NULL,
        # since it's purely unlisted.
        assert not doc('.incomplete')

        # Rest of the details should be shown, but not the AMO-specific stuff.
        assert not doc('.item-info')
        assert doc('.item-details')

    def test_mixed_versions_addon_with_incomplete_metadata(self):
        self.change_channel_for_addon(self.addon, amo.CHANNEL_UNLISTED)
        version = version_factory(addon=self.addon, channel=amo.CHANNEL_LISTED)
        version.update(license=None)
        self.addon.update(status=amo.STATUS_NULL)
        self.addon.reload()
        assert not self.addon.has_complete_metadata()

        response = self.client.get(self.url)
        doc = pq(response.content)
        assert doc('.incomplete').text() == (
            'This add-on is missing some required information before it can be'
            ' submitted for publication.'
        )
        assert doc('form.resume').attr('action') == (
            url_reverse('devhub.request-review', self.addon.slug)
        )
        assert doc('button.link').text() == 'Resume'

    def test_no_versions_addon(self):
        self.addon.current_version.delete()

        response = self.client.get(self.url)
        doc = pq(response.content)
        assert doc('.incomplete').text() == ("This add-on doesn't have any versions.")


class TestDevRequired(TestCase):
    fixtures = ['base/users', 'base/addon_3615']

    def setUp(self):
        super().setUp()
        self.addon = Addon.objects.get(id=3615)
        self.edit_page_url = self.addon.get_dev_url('edit')
        self.get_url = self.addon.get_dev_url('versions')
        self.delete_url = self.addon.get_dev_url('delete')
        self.client.force_login(UserProfile.objects.get(email='del@icio.us'))
        self.au = self.addon.addonuser_set.get(user__email='del@icio.us')
        assert self.au.role == amo.AUTHOR_ROLE_OWNER

    def test_anon(self):
        self.client.logout()
        self.assertLoginRedirects(self.client.get(self.get_url), self.get_url)
        self.assertLoginRedirects(
            self.client.get(self.edit_page_url), self.edit_page_url
        )

    def test_dev_get(self):
        response = self.client.get(self.get_url)
        assert response.status_code == 200
        doc = pq(response.content)
        assert 'no-edit' not in doc('body')[0].attrib['class']
        response = self.client.get(self.edit_page_url)
        assert response.status_code == 200
        doc = pq(response.content)
        assert 'no-edit' not in doc('body')[0].attrib['class']

    def test_dev_post(self):
        self.assert3xx(self.client.post(self.delete_url), self.get_url)

    def test_disabled_post_owner(self):
        self.addon.update(status=amo.STATUS_DISABLED)
        response = self.client.get(self.get_url)
        assert response.status_code == 200
        doc = pq(response.content)
        assert 'no-edit' in doc('body')[0].attrib['class']
        assert self.client.post(self.delete_url).status_code == 403

    def test_disabled_post_admin(self):
        self.addon.update(status=amo.STATUS_DISABLED)
        self.client.force_login(UserProfile.objects.get(email='admin@mozilla.com'))
        response = self.client.get(self.get_url)
        assert response.status_code == 200
        doc = pq(response.content)
        assert 'no-edit' not in doc('body')[0].attrib['class']
        self.assert3xx(self.client.post(self.delete_url), self.get_url)

    def test_dev_promoted_status(self):
        self.make_addon_promoted(
            addon=self.addon,
            api_name='badged',
            name='Recommended',
            badged=True,
        )
        self.make_addon_promoted(
            addon=self.addon, api_name='line', name='By Firefox', badged=True
        )
        self.make_addon_promoted(
            addon=self.addon, api_name='spotlight', name='Spotlight', badged=False
        )
        self.addon.approve_for_version()
        assert 'badged' in self.addon.promoted_groups().api_name
        assert 'line' in self.addon.promoted_groups().api_name
        assert 'spotlight' in self.addon.promoted_groups().api_name

        response = self.client.get(self.get_url)
        assert response.status_code == 200
        doc = pq(response.content)
        assert 'Recommended' in doc('.addon-listed-status').text()
        assert 'By Firefox' in doc('.addon-listed-status').text()
        assert 'Spotlight' not in doc('.addon-listed-status').text()


class TestVersionStats(TestCase):
    fixtures = ['base/users', 'base/addon_3615']

    def setUp(self):
        super().setUp()
        self.client.force_login(UserProfile.objects.get(email='admin@mozilla.com'))

    def test_counts(self):
        addon = Addon.objects.get(id=3615)
        version = addon.current_version
        user = UserProfile.objects.get(email='admin@mozilla.com')
        for _ in range(10):
            Rating.objects.create(addon=addon, user=user, version=addon.current_version)

        url = reverse('devhub.versions.stats', args=[addon.slug])
        data = json.loads(force_str(self.client.get(url).content))
        exp = {
            str(version.id): {
                'reviews': 10,
                'files': 1,
                'version': version.version,
                'id': version.id,
            }
        }
        self.assertDictEqual(data, exp)


class TestDelete(TestCase):
    fixtures = ['base/addon_3615']

    def setUp(self):
        super().setUp()
        self.get_addon = lambda: Addon.objects.filter(id=3615)
        self.client.force_login(UserProfile.objects.get(email='del@icio.us'))
        self.user = UserProfile.objects.get(email='del@icio.us')
        self.get_url = lambda: self.get_addon()[0].get_dev_url('delete')

    def test_post_not(self):
        response = self.client.post(self.get_url(), follow=True)
        assert pq(response.content)('.notification-box').text() == (
            'URL name was incorrect. Add-on was not deleted.'
        )
        assert self.get_addon().exists()
        self.assert3xx(response, self.get_addon()[0].get_dev_url('versions'))

    def test_post(self):
        self.get_addon().get().update(slug='addon-slug')
        response = self.client.post(self.get_url(), {'slug': 'addon-slug'}, follow=True)
        assert pq(response.content)('.notification-box').text() == ('Add-on deleted.')
        assert not self.get_addon().exists()
        self.assert3xx(response, reverse('devhub.addons'))

    def test_post_wrong_slug(self):
        self.get_addon().get().update(slug='addon-slug')
        response = self.client.post(self.get_url(), {'slug': 'theme-slug'}, follow=True)
        assert pq(response.content)('.notification-box').text() == (
            'URL name was incorrect. Add-on was not deleted.'
        )
        assert self.get_addon().exists()
        self.assert3xx(response, self.get_addon()[0].get_dev_url('versions'))

    def test_post_statictheme(self):
        theme = addon_factory(
            name='xpi name',
            type=amo.ADDON_STATICTHEME,
            slug='stheme-slug',
            users=[self.user],
        )
        response = self.client.post(
            theme.get_dev_url('delete'), {'slug': 'stheme-slug'}, follow=True
        )
        assert pq(response.content)('.notification-box').text() == ('Theme deleted.')
        assert not Addon.objects.filter(id=theme.id).exists()
        self.assert3xx(response, reverse('devhub.themes'))

    def test_post_statictheme_wrong_slug(self):
        theme = addon_factory(
            name='xpi name',
            type=amo.ADDON_STATICTHEME,
            slug='stheme-slug',
            users=[self.user],
        )
        response = self.client.post(
            theme.get_dev_url('delete'), {'slug': 'foo-slug'}, follow=True
        )
        assert pq(response.content)('.notification-box').text() == (
            'URL name was incorrect. Theme was not deleted.'
        )
        assert Addon.objects.filter(id=theme.id).exists()
        self.assert3xx(response, theme.get_dev_url('versions'))


class TestHome(TestCase):
    fixtures = ['base/addon_3615', 'base/users']

    def setUp(self):
        super().setUp()
        self.user_profile = UserProfile.objects.get(email='del@icio.us')
        self.client.force_login(self.user_profile)
        self.url = reverse('devhub.index')
        self.addon = Addon.objects.get(pk=3615)

    def get_pq(self):
        response = self.client.get(self.url)
        assert response.status_code == 200
        return pq(response.content)

    def test_basic_logged_out(self):
        self.client.logout()
        response = self.client.get(self.url)
        assert response.status_code == 200
        self.assertTemplateUsed(response, 'devhub/index.html')
        assert b'Customize Firefox' in response.content

    def test_default_lang_selected(self):
        self.client.logout()
        doc = self.get_pq()
        selected_value = doc('#language option:selected').attr('value')
        assert selected_value == 'en-us'

    @override_switch('suppressed-email', active=True)
    def test_suppressed_email_logged_out(self):
        self.client.logout()
        SuppressedEmail.objects.create(email=self.user_profile.email)

        doc = self.get_pq()

        assert doc('#suppressed-email').length == 0

    @override_switch('suppressed-email', active=True)
    def test_suppressed_email_displayed(self):
        SuppressedEmail.objects.create(email=self.user_profile.email)

        doc = self.get_pq()

        assert self.user_profile.email in doc('#suppressed-email').text()
        assert doc('#suppressed-email').length == 1
        assert 'Learn more' in doc('#suppressed-email a').text()
        assert reverse('devhub.email_verification') in doc('#suppressed-email a').attr(
            'href'
        )

    @override_switch('suppressed-email', active=False)
    def test_suppressed_email_hidden_by_flase(self):
        SuppressedEmail.objects.create(email=self.user_profile.email)

        doc = self.get_pq()

        assert doc('#suppressed-email').length == 0

    @override_switch('suppressed-email', active=False)
    def test_unsuppressed_email(self):
        doc = self.get_pq()

        assert doc('#suppressed-email').length == 0

    def test_basic_logged_in(self):
        response = self.client.get(self.url)
        assert response.status_code == 200
        self.assertTemplateUsed(response, 'devhub/index.html')
        assert b'My Add-ons' in response.content

    def test_my_addons_addon_versions_link(self):
        self.client.force_login(UserProfile.objects.get(email='del@icio.us'))

        doc = self.get_pq()
        addon_list = doc('.DevHub-MyAddons-list')

        href = addon_list.find('.DevHub-MyAddons-item-versions a').attr('href')
        assert href == self.addon.get_dev_url('versions')

    def test_my_addons(self):
        statuses = [
            (amo.STATUS_NOMINATED, amo.STATUS_AWAITING_REVIEW, 'Awaiting Review'),
            (amo.STATUS_APPROVED, amo.STATUS_AWAITING_REVIEW, 'Approved'),
            (
                amo.STATUS_REJECTED,
                amo.STATUS_AWAITING_REVIEW,
                'Listing Content Rejected',
            ),
            (amo.STATUS_REJECTED, amo.STATUS_APPROVED, 'Listing Content Rejected'),
            (amo.STATUS_DISABLED, amo.STATUS_APPROVED, 'Disabled by Mozilla'),
        ]

        latest_version = self.addon.find_latest_version(amo.CHANNEL_LISTED)
        latest_file = latest_version.file

        for addon_status, file_status, status_str in statuses:
            latest_file.update(status=file_status)
            self.addon.update(status=addon_status)

            doc = self.get_pq()
            addon_item = doc('.DevHub-MyAddons-list .DevHub-MyAddons-item')
            assert addon_item.length == 1
            assert addon_item.find('.DevHub-MyAddons-item-edit').attr(
                'href'
            ) == self.addon.get_dev_url('edit')
            if self.addon.type != amo.ADDON_STATICTHEME:
                assert self.addon.get_icon_url(64) in addon_item.html()
            else:
                assert self.addon.current_previews[0].thumbnail_url in (
                    addon_item.html()
                )

            assert (
                status_str == addon_item.find('.DevHub-MyAddons-VersionStatus').text()
            )

        Addon.objects.all().delete()
        assert self.get_pq()('.DevHub-MyAddons-list .DevHub-MyAddons-item').length == 0

    def test_my_addons_recommended(self):
        self.make_addon_promoted(
            addon=self.addon,
            api_name='badged',
            name='Recommended',
            badged=True,
            approve_version=True,
        )
        latest_version = self.addon.find_latest_version(amo.CHANNEL_LISTED)
        latest_file = latest_version.file
        statuses = [
            (amo.STATUS_NOMINATED, amo.STATUS_AWAITING_REVIEW, 'Awaiting Review'),
            (
                amo.STATUS_APPROVED,
                amo.STATUS_AWAITING_REVIEW,
                'Approved and Recommended',
            ),
            (amo.STATUS_DISABLED, amo.STATUS_APPROVED, 'Disabled by Mozilla'),
        ]

        for addon_status, file_status, status_str in statuses:
            latest_file.update(status=file_status)
            self.addon.update(status=addon_status)

            doc = self.get_pq()
            addon_item = doc('.DevHub-MyAddons-list .DevHub-MyAddons-item')
            assert addon_item.length == 1
            assert addon_item.find('.DevHub-MyAddons-item-edit').attr(
                'href'
            ) == self.addon.get_dev_url('edit')
            if self.addon.type != amo.ADDON_STATICTHEME:
                assert self.addon.get_icon_url(64) in addon_item.html()
            else:
                assert self.addon.current_previews[0].thumbnail_url in (
                    addon_item.html()
                )

            assert (
                status_str == addon_item.find('.DevHub-MyAddons-VersionStatus').text()
            )

        Addon.objects.all().delete()
        assert self.get_pq()('.DevHub-MyAddons-list .DevHub-MyAddons-item').length == 0

    def test_my_addons_with_static_theme(self):
        self.addon.update(type=amo.ADDON_STATICTHEME)
        VersionPreview.objects.create(version=self.addon.current_version)
        self.test_my_addons()

    def test_my_addons_incomplete(self):
        self.addon.update(status=amo.STATUS_NULL)
        # Make add-on incomplete
        AddonCategory.objects.filter(addon=self.addon).delete()
        doc = self.get_pq()
        addon_item = doc('.DevHub-MyAddons-list .DevHub-MyAddons-item')
        assert addon_item.length == 1
        assert addon_item.find('.DevHub-MyAddons-item-edit').attr(
            'href'
        ) == self.addon.get_dev_url('edit')

    def test_my_addons_no_disabled_or_deleted(self):
        self.addon.update(status=amo.STATUS_APPROVED, disabled_by_user=True)
        doc = self.get_pq()

        addon_item = doc('.DevHub-MyAddons-list .DevHub-MyAddons-item')
        assert addon_item.length == 1
        assert addon_item.find('.DevHub-MyAddons-VersionStatus').text() == 'Invisible'


class TestActivityFeed(TestCase):
    fixtures = ('base/users', 'base/addon_3615')

    def setUp(self):
        super().setUp()
        self.client.force_login(UserProfile.objects.get(email='del@icio.us'))
        self.addon = Addon.objects.get(id=3615)
        self.version = self.addon.versions.first()
        self.action_user = UserProfile.objects.get(email='reviewer@mozilla.com')
        ActivityLog.objects.all().delete()

    def test_feed_for_all(self):
        response = self.client.get(reverse('devhub.feed_all'))
        assert response.status_code == 200
        doc = pq(response.content)
        assert doc('header h2').text() == 'Recent Activity for My Add-ons'

    def test_feed_for_addon(self):
        response = self.client.get(reverse('devhub.feed', args=[self.addon.slug]))
        assert response.status_code == 200
        doc = pq(response.content)
        assert doc('header h2').text() == ('Recent Activity for %s' % self.addon.name)

    def test_feed_disabled(self):
        self.addon.update(status=amo.STATUS_DISABLED)
        response = self.client.get(reverse('devhub.feed', args=[self.addon.slug]))
        assert response.status_code == 200

    def test_feed_disabled_anon(self):
        self.client.logout()
        response = self.client.get(reverse('devhub.feed', args=[self.addon.slug]))
        assert response.status_code == 302

    def add_log(self, action=amo.LOG.ADD_RATING):
        core.set_user(self.action_user)
        ActivityLog.objects.create(action, self.addon, self.version)

    def add_hidden_log(self, action=amo.LOG.REVIEWER_PRIVATE_COMMENT):
        self.add_log(action=action)

    def test_feed_hidden(self):
        self.add_hidden_log()
        self.add_hidden_log(amo.LOG.OBJECT_ADDED)
        res = self.client.get(reverse('devhub.feed', args=[self.addon.slug]))
        doc = pq(res.content)
        assert len(doc('#recent-activity li.item')) == 0

    def test_addons_hidden(self):
        self.add_hidden_log()
        self.add_hidden_log(amo.LOG.OBJECT_ADDED)
        res = self.client.get(reverse('devhub.addons'))
        doc = pq(res.content)
        assert len(doc('.recent-activity li.item')) == 0

    def test_unlisted_addons_dashboard(self):
        """Unlisted addons are displayed in the feed on the dashboard page."""
        self.change_channel_for_addon(self.addon, amo.CHANNEL_UNLISTED)
        self.add_log()
        res = self.client.get(reverse('devhub.addons'))
        doc = pq(res.content)
        assert len(doc('.recent-activity li.item')) == 2

    def test_unlisted_addons_feed_sidebar(self):
        """Unlisted addons are displayed in the left side in the feed page."""
        self.change_channel_for_addon(self.addon, amo.CHANNEL_UNLISTED)
        self.add_log()
        res = self.client.get(reverse('devhub.feed_all'))
        doc = pq(res.content)
        # First li is "All My Add-ons".
        assert len(doc('#refine-addon li')) == 2

    def test_unlisted_addons_feed(self):
        """Unlisted addons are displayed in the feed page."""
        self.change_channel_for_addon(self.addon, amo.CHANNEL_UNLISTED)
        self.add_log()
        res = self.client.get(reverse('devhub.feed_all'))
        doc = pq(res.content)
        assert len(doc('#recent-activity .item')) == 2

    def test_unlisted_addons_feed_filter(self):
        """Feed page can be filtered on unlisted addon."""
        self.change_channel_for_addon(self.addon, amo.CHANNEL_UNLISTED)
        self.add_log()
        res = self.client.get(reverse('devhub.feed', args=[self.addon.slug]))
        doc = pq(res.content)
        assert len(doc('#recent-activity .item')) == 2

    def test_names_for_action_users(self):
        self.add_log(action=amo.LOG.CREATE_ADDON)
        self.add_log(action=amo.LOG.APPROVE_VERSION)

        response = self.client.get(reverse('devhub.feed', args=[self.addon.slug]))
        doc = pq(response.content)
        timestamp = doc('#recent-activity div.item p.timestamp')
        assert len(timestamp) == 2
        assert self.action_user.name
        assert 'by %s' % GENERIC_USER_NAME in timestamp.eq(0).html()
        assert 'by %s' % self.action_user.name in timestamp.eq(1).html()

    def test_addons_dashboard_name(self):
        self.add_log(action=amo.LOG.CREATE_ADDON)
        self.add_log(action=amo.LOG.APPROVE_VERSION)
        res = self.client.get(reverse('devhub.addons'))
        doc = pq(res.content)
        timestamp = doc('.recent-activity li.item span.activity-timestamp')
        assert len(timestamp) == 2
        assert self.action_user.name
        assert 'by %s' % GENERIC_USER_NAME in timestamp.eq(0).html()
        assert 'by %s' % self.action_user.name in timestamp.eq(1).html()
        assert '<a href=' not in timestamp.eq(0).html()


class TestDeveloperAgreement(TestCase):
    fixtures = ['base/addon_3615', 'base/addon_5579', 'base/users']

    def setUp(self):
        super().setUp()
        self.client.force_login(UserProfile.objects.get(email='del@icio.us'))
        self.user = UserProfile.objects.get(email='del@icio.us')
        self.user.update(last_login_ip='192.168.1.1')

    def test_agreement_read(self):
        self.user.update(read_dev_agreement=self.days_ago(0))
        response = self.client.get(reverse('devhub.developer_agreement'))
        self.assert3xx(response, reverse('devhub.index'))

    def test_custom_redirect(self):
        self.user.update(read_dev_agreement=self.days_ago(0))
        response = self.client.get(
            '%s%s%s'
            % (
                reverse('devhub.developer_agreement'),
                '?to=',
                quote(reverse('devhub.api_key')),
            )
        )
        self.assert3xx(response, reverse('devhub.api_key'))

    def test_agreement_unread_captcha_inactive(self):
        self.user.update(read_dev_agreement=None)
        response = self.client.get(reverse('devhub.developer_agreement'))
        assert response.status_code == 200
        assert 'agreement_form' in response.context
        form = response.context['agreement_form']
        assert 'recaptcha' not in form.fields
        doc = pq(response.content)
        assert doc('.g-recaptcha') == []

    @override_switch('developer-agreement-captcha', active=True)
    def test_agreement_unread_captcha_active(self):
        self.user.update(read_dev_agreement=None)
        response = self.client.get(reverse('devhub.developer_agreement'))
        assert response.status_code == 200
        assert 'agreement_form' in response.context
        form = response.context['agreement_form']
        assert 'recaptcha' in form.fields
        doc = pq(response.content)
        assert doc('.g-recaptcha')

    def test_agreement_submit_success(self):
        self.user.update(read_dev_agreement=None)
        response = self.client.post(
            reverse('devhub.developer_agreement'),
            data={
                'distribution_agreement': 'on',
                'review_policy': 'on',
            },
        )
        assert response.status_code == 302
        assert response['Location'] == reverse('devhub.index')
        self.user.reload()
        self.assertCloseToNow(self.user.read_dev_agreement)

    @override_switch('developer-agreement-captcha', active=True)
    def test_agreement_submit_captcha_active_error(self):
        self.user.update(read_dev_agreement=None)
        response = self.client.post(reverse('devhub.developer_agreement'))

        # Captcha is properly rendered
        doc = pq(response.content)
        assert doc('.g-recaptcha')

        assert 'recaptcha' in response.context['agreement_form'].errors

    @override_switch('developer-agreement-captcha', active=True)
    def test_agreement_submit_captcha_active_success(self):
        self.user.update(read_dev_agreement=None)
        verify_data = urlencode(
            {
                'secret': '',
                'remoteip': '127.0.0.1',
                'response': 'test',
            }
        )

        responses.add(
            responses.GET,
            'https://www.google.com/recaptcha/api/siteverify?' + verify_data,
            json={'error-codes': [], 'success': True},
        )

        response = self.client.post(
            reverse('devhub.developer_agreement'),
            data={
                'g-recaptcha-response': 'test',
                'distribution_agreement': 'on',
                'review_policy': 'on',
            },
        )

        assert response.status_code == 302
        assert response['Location'] == reverse('devhub.index')
        self.user.reload()
        self.assertCloseToNow(self.user.read_dev_agreement)

    def test_agreement_read_but_too_long_ago(self):
        set_config('last_dev_agreement_change_date', '2018-01-01 12:00')
        before_agreement_last_changed = datetime(2018, 1, 1, 12, 0) - timedelta(days=1)
        self.user.update(read_dev_agreement=before_agreement_last_changed)
        response = self.client.get(reverse('devhub.developer_agreement'))
        assert response.status_code == 200
        assert 'agreement_form' in response.context

    @mock.patch('olympia.users.utils.RestrictionChecker.is_submission_allowed')
    def test_cant_submit_agreement_if_restricted(self, is_submission_allowed_mock):
        is_submission_allowed_mock.return_value = False
        self.user.update(read_dev_agreement=None)
        response = self.client.post(
            reverse('devhub.developer_agreement'),
            data={
                'distribution_agreement': 'on',
                'review_policy': 'on',
            },
        )
        assert response.status_code == 200
        assert response.context['agreement_form'].is_valid() is False
        self.user.reload()
        assert self.user.read_dev_agreement is None
        assert is_submission_allowed_mock.call_count == 2
        # First call is from the form, and it's not checking the agreement,
        # it's just to see if the user is restricted.
        assert is_submission_allowed_mock.call_args_list[0] == (
            (),
            {'check_dev_agreement': False},
        )
        # Second call is from the view itself, no arguments
        assert is_submission_allowed_mock.call_args_list[1] == ((), {})

    def test_cant_submit_agreement_if_restricted_functional(self):
        # Like test_cant_submit_agreement_if_restricted() but with no mocks,
        # picking a single restriction and making sure it's working properly.
        IPNetworkUserRestriction.objects.create(network='127.0.0.1/32')
        self.user.update(read_dev_agreement=None)
        response = self.client.post(
            reverse('devhub.developer_agreement'),
            data={
                'distribution_agreement': 'on',
                'review_policy': 'on',
            },
        )
        assert response.status_code == 200
        assert response.context['agreement_form'].is_valid() is False
        doc = pq(response.content)
        assert doc('.addon-submission-process').text() == (
            'Multiple submissions violating our policies have been sent '
            'from your location. The IP address has been blocked.\n'
            'More information on Developer Accounts'
        )

    @mock.patch('olympia.users.utils.RestrictionChecker.is_submission_allowed')
    def test_agreement_page_shown_if_restricted(self, is_submission_allowed_mock):
        # Like test_agreement_read() above, but with a restricted user: they
        # are shown the agreement page again instead of redirecting to the
        # api keys page.
        is_submission_allowed_mock.return_value = False
        self.user.update(read_dev_agreement=self.days_ago(0))
        response = self.client.get(reverse('devhub.developer_agreement'))
        assert response.status_code == 200
        assert 'agreement_form' in response.context


@override_switch('developer-submit-addon-captcha', active=True)
class TestAPIKeyPage(TestCase):
    fixtures = ['base/addon_3615', 'base/users']

    def setUp(self):
        super().setUp()
        self.url = reverse('devhub.api_key')
        self.client.force_login_with_2fa(UserProfile.objects.get(email='del@icio.us'))
        self.user = UserProfile.objects.get(email='del@icio.us')
        self.user.update(last_login_ip='192.168.1.1')

    def _submit_actions(self, doc):
        return doc('form[name=api-credentials-form] button[type=submit][name=action]')

    def _inputs(self, doc):
        return doc('form[name=api-credentials-form] input')

    def test_key_redirect(self):
        self.user.update(read_dev_agreement=None)
        response = self.client.get(reverse('devhub.api_key'))
        self.assert3xx(
            response,
            '%s%s'
            % (
                reverse('devhub.developer_agreement'),
                '?to=%2Fen-US%2Fdevelopers%2Faddon%2Fapi%2Fkey%2F',
            ),
        )

    def test_redirect_if_restricted(self):
        IPNetworkUserRestriction.objects.create(network='127.0.0.1/32')
        response = self.client.get(reverse('devhub.api_key'))
        self.assert3xx(
            response,
            '%s%s'
            % (
                reverse('devhub.developer_agreement'),
                '?to=%2Fen-US%2Fdevelopers%2Faddon%2Fapi%2Fkey%2F',
            ),
        )

    def test_view_without_credentials_not_confirmed_yet(self):
        response = self.client.get(self.url)
        assert response.status_code == 200
        doc = pq(response.content)
        form = response.context['form']
        assert 'recaptcha' in form.fields
        (confirm_button,) = self._submit_actions(doc)
        assert 'Confirm email address' in confirm_button.text
        assert confirm_button.get('value') == APIKeyForm.ACTION_CHOICES.CONFIRM

    def test_view_with_credentials_not_confirmed_yet(self):
        apikey = APIKey.objects.create(
            user=self.user,
            type=SYMMETRIC_JWT_TYPE,
            key='some-jwt-key',
            secret='some-generated-jwt-secret',
        )
        response = self.client.get(self.url)
        assert response.status_code == 200
        doc = pq(response.content)
        info = doc('.api-credentials dd')
        assert info[0].text_content() == defaultfilters.date(apikey.created)
        assert info[1].text_content() == apikey.key
        assert apikey.secret not in info[2].text_content().strip()
        assert info[2].text_content().strip() == (
            'some-gen................................................t-secret'
        )
        (revoke_button,) = self._submit_actions(doc)

        assert 'Revoke' in revoke_button.text
        assert revoke_button.get('value') == APIKeyForm.ACTION_CHOICES.REVOKE

    def test_view_with_credentials_confirmed(self):
        APIKeyConfirmation.objects.create(
            user=self.user, token='doesnt matter', confirmed_once=True
        )
        apikey = APIKey.objects.create(
            user=self.user,
            type=SYMMETRIC_JWT_TYPE,
            key='some-jwt-key',
            secret='some-jwt-secret-which-has-the-right-length-that-is-64-chars-long',
            created=self.days_ago(45),
        )
        response = self.client.get(self.url)
        assert response.status_code == 200
        doc = pq(response.content)
        info = doc('.api-credentials dd')
        assert info[0].text_content() == defaultfilters.date(apikey.created)
        assert info[1].text_content() == apikey.key
        assert apikey.secret not in info[2].text_content().strip()
        assert info[2].text_content().strip() == (
            'some-jwt................................................ars-long'
        )
        revoke_button, regenerate_button = self._submit_actions(doc)

        assert 'Revoke' in revoke_button.text
        assert revoke_button.get('value') == APIKeyForm.ACTION_CHOICES.REVOKE

        assert 'Revoke and regenerate credentials' in regenerate_button.text
        assert regenerate_button.get('value') == APIKeyForm.ACTION_CHOICES.REGENERATE

    def test_view_without_credentials_confirmation_requested_no_token(self):
        APIKeyConfirmation.objects.create(
            user=self.user, token='doesnt matter', confirmed_once=False
        )
        response = self.client.get(self.url)
        assert response.status_code == 200
        doc = pq(response.content)
        form = response.context['form']
        assert 'confirmation_token' not in form.fields

        (resend_confirmation_button,) = self._submit_actions(doc)
        assert 'Re-send email confirmation' in resend_confirmation_button.text
        assert (
            resend_confirmation_button.get('value')
            == APIKeyForm.ACTION_CHOICES.RESEND_CONFIRM
        )
        # Link to show resend email button is present.
        assert doc('.show-resend-button')

    def test_view_without_credentials_confirmation_requested_with_token(self):
        APIKeyConfirmation.objects.create(
            user=self.user, token='secrettoken', confirmed_once=False
        )
        self.url += '?token=secrettoken'
        response = self.client.get(self.url)
        assert response.status_code == 200
        doc = pq(response.content)
        form = response.context['form']
        assert 'confirmation_token' in form.fields

        _, confirmation_token = self._inputs(doc)
        assert confirmation_token.value == 'secrettoken'

        (generate_button,) = self._submit_actions(doc)
        assert 'Generate new credentials' in generate_button.text
        assert generate_button.get('value') == APIKeyForm.ACTION_CHOICES.GENERATE

    def test_view_no_credentials_has_been_confirmed_once(self):
        APIKeyConfirmation.objects.create(
            user=self.user, token='doesnt matter', confirmed_once=True
        )
        response = self.client.get(self.url)
        assert response.status_code == 200
        doc = pq(response.content)
        # Link to resend the email is no longer present.
        assert not doc('.show-resend-button')
        (confirm_button,) = self._submit_actions(doc)
        assert 'Generate new credentials' in confirm_button.text
        assert confirm_button.get('value') == APIKeyForm.ACTION_CHOICES.GENERATE

    @time_machine.travel('2026-03-22 14:13', tick=False)
    def test_create_new_credentials_has_been_confirmed_once(self):
        APIKeyConfirmation.objects.create(
            user=self.user, token='doesnt matter', confirmed_once=True
        )
        created_date = datetime.now()
        patch = mock.patch('olympia.devhub.forms.APIKey.new_jwt_credentials')
        with patch as mock_creator:
            mock_creator.return_value.created = created_date
            mock_creator.return_value.key = 'fake-new-jwt-key'
            mock_creator.return_value.secret = 'fake-new-jwt-secret'
            response = self.client.post(
                self.url, data={'action': APIKeyForm.ACTION_CHOICES.GENERATE}
            )
        mock_creator.assert_called_with(self.user)

        assert len(mail.outbox) == 1
        message = mail.outbox[0]
        assert message.to == [self.user.email]
        assert message.subject == 'New API key created'
        assert reverse('devhub.api_key') in message.body
        assert 'fake-new-jwt-key' in message.body
        assert 'fake-new-jwt-secret' not in message.body

        assert response.status_code == 200
        doc = pq(response.content)
        info = doc('.api-credentials dd')
        assert info[0].text_content() == 'March 22, 2026'
        assert info[1].text_content() == 'fake-new-jwt-key'
        assert info[2].text_content().strip() == 'fake-new-jwt-secret'

    def test_create_new_credentials_confirming_with_token(self):
        confirmation = APIKeyConfirmation.objects.create(
            user=self.user, token='secrettoken', confirmed_once=False
        )
        assert not APIKey.objects.filter(user=self.user).exists()
        response = self.client.post(
            self.url,
            data={
                'action': APIKeyForm.ACTION_CHOICES.GENERATE,
                'confirmation_token': 'secrettoken',
            },
        )
        assert APIKey.objects.filter(user=self.user).exists()
        apikey = APIKey.objects.filter(user=self.user).get()
        assert len(mail.outbox) == 1
        message = mail.outbox[0]
        assert message.to == [self.user.email]
        assert message.subject == 'New API key created'
        assert reverse('devhub.api_key') in message.body
        assert apikey.key in message.body
        assert str(apikey) not in message.body
        assert markupsafe.escape(apikey) not in message.body
        assert apikey.secret not in message.body

        confirmation.reload()
        assert confirmation.confirmed_once

        assert response.status_code == 200
        doc = pq(response.content)
        info = doc('.api-credentials dd')
        assert info[1].text_content() == apikey.key
        assert info[2].text_content().strip() == apikey.secret

        # We removed the confirmation token from the form after confirming.
        assert 'confirmation_token' not in response.context['form'].fields
        assert not doc('#id_confirmation_token')

    def test_create_new_credentials_not_confirmed_yet(self):
        assert not APIKey.objects.filter(user=self.user).exists()
        assert not APIKeyConfirmation.objects.filter(user=self.user).exists()
        response = self.client.post(
            self.url,
            data={
                'action': APIKeyForm.ACTION_CHOICES.CONFIRM,
                'g-recaptcha-response': 'test',
            },
        )
        self.assert3xx(response, self.url)

        # Since there was no credentials are no confirmation yet, this should
        # create a confirmation, send an email with the token, but not create
        # credentials yet.
        assert len(mail.outbox) == 1
        message = mail.outbox[0]
        assert message.to == [self.user.email]
        assert not APIKey.objects.filter(user=self.user).exists()
        assert APIKeyConfirmation.objects.filter(user=self.user).exists()
        confirmation = APIKeyConfirmation.objects.filter(user=self.user).get()
        assert confirmation.token
        assert not confirmation.confirmed_once
        token = confirmation.token
        expected_url = (
            f'http://testserver/en-US/developers/addon/api/key/?token={token}'
        )
        assert message.subject == 'Confirmation for developer API keys'
        assert expected_url in message.body

    def test_create_new_credentials_confirmation_exists_no_token_passed(self):
        confirmation = APIKeyConfirmation.objects.create(
            user=self.user, token='doesnt matter', confirmed_once=False
        )
        response = self.client.post(
            self.url, data={'action': APIKeyForm.ACTION_CHOICES.GENERATE}
        )
        assert len(mail.outbox) == 0
        assert not APIKey.objects.filter(user=self.user).exists()
        confirmation.reload()
        assert not confirmation.confirmed_once  # Unchanged
        form = response.context['form']
        assert not form.is_valid()
        assert '__all__' in form.errors

    def test_create_new_credentials_confirmation_exists_token_is_wrong(self):
        confirmation = APIKeyConfirmation.objects.create(
            user=self.user, token='sometoken', confirmed_once=False
        )
        response = self.client.post(
            self.url,
            data={
                'action': APIKeyForm.ACTION_CHOICES.GENERATE,
                'confirmation_token': 'wrong',
            },
        )
        # Nothing should have happened, the user will just see the rendered form errors
        assert len(mail.outbox) == 0
        assert not APIKey.objects.filter(user=self.user).exists()
        confirmation.reload()
        assert not confirmation.confirmed_once
        form = response.context['form']
        assert form.is_valid() is False
        assert 'confirmation_token' in form.errors

    def test_delete_and_recreate_credentials_has_been_confirmed_once(self):
        APIKeyConfirmation.objects.create(
            user=self.user, token='doesnt matter', confirmed_once=True
        )
        old_key = APIKey.objects.create(
            user=self.user,
            type=SYMMETRIC_JWT_TYPE,
            key='some-jwt-key',
            secret='some-jwt-secret',
        )
        response = self.client.post(
            self.url, data={'action': APIKeyForm.ACTION_CHOICES.REGENERATE}
        )

        old_key = APIKey.objects.get(pk=old_key.pk)
        assert old_key.is_active is None

        new_key = APIKey.get_jwt_key(user=self.user)
        assert new_key.key != old_key.key
        assert new_key.secret != old_key.secret

        assert response.status_code == 200
        doc = pq(response.content)
        info = doc('.api-credentials dd')
        assert info[1].text_content() == new_key.key
        assert info[2].text_content().strip() == new_key.secret

    def test_delete_and_recreate_credentials_has_not_been_confirmed_yet(self):
        old_key = APIKey.objects.create(
            user=self.user,
            type=SYMMETRIC_JWT_TYPE,
            key='some-jwt-key',
            secret='some-jwt-secret',
        )
        response = self.client.post(
            self.url, data={'action': APIKeyForm.ACTION_CHOICES.REGENERATE}
        )
        form = response.context['form']
        assert not form.is_valid()
        assert '__all__' in form.errors

        # We cannot regenerate without a confirmation
        assert old_key.reload().is_active

        # Since there was no confirmation, the user can revoke the current key
        # effectively starting from the beginning with recaptcha and confirmation.
        response = self.client.post(
            self.url, data={'action': APIKeyForm.ACTION_CHOICES.REVOKE}
        )
        self.assert3xx(response, self.url)
        assert len(mail.outbox) == 1
        assert 'revoked' in mail.outbox[0].body
        message = mail.outbox[0]
        assert message.to == [self.user.email]
        assert old_key.key in message.body
        assert str(old_key) not in message.body
        assert markupsafe.escape(old_key) not in message.body
        assert not APIKey.objects.filter(user=self.user, is_active=True).exists()
        assert not APIKeyConfirmation.objects.filter(user=self.user).exists()

        # Now the user is at the beginning and can generate new credentials
        response = self.client.get(self.url)
        assert response.status_code == 200
        form = response.context['form']
        assert 'recaptcha' in form.fields

    def test_delete_credentials(self):
        old_key = APIKey.objects.create(
            user=self.user,
            type=SYMMETRIC_JWT_TYPE,
            key='some-jwt-key',
            secret='some-jwt-secret',
        )
        response = self.client.post(
            self.url, data={'action': APIKeyForm.ACTION_CHOICES.REVOKE}
        )
        self.assert3xx(response, self.url)

        old_key = APIKey.objects.get(pk=old_key.pk)
        assert old_key.is_active is None

        assert len(mail.outbox) == 1
        assert 'revoked' in mail.outbox[0].body

    def test_enforce_2fa(self):
        self.client.logout()
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        expected_location = fxa_login_url(
            config=settings.FXA_CONFIG['default'],
            state=self.client.session['fxa_state'],
            next_path=self.url,
            enforce_2fa=True,
            login_hint=self.user.email,
        )
        self.assert3xx(response, expected_location)

    @override_switch('developer-submit-addon-captcha', active=False)
    def test_recaptcha_is_disabled(self):
        response = self.client.get(self.url)
        form = response.context['form']
        assert 'recaptcha' not in form.fields

    def test_post_token_preferred_over_get_token(self):
        APIKeyConfirmation.objects.create(
            user=self.user, token='secrettoken', confirmed_once=False
        )
        response = self.client.post(
            f'{self.url}?token=secrettoken',
            data={
                'action': APIKeyForm.ACTION_CHOICES.GENERATE,
                'confirmation_token': 'wrong',
            },
        )
        form = response.context['form']
        assert not form.is_valid()
        assert 'confirmation_token' in form.errors
        assert form.data.get('confirmation_token') == 'wrong'

    def test_send_confirmation_again(self):
        confirmation = APIKeyConfirmation.objects.create(
            user=self.user, token='old token', confirmed_once=False
        )
        response = self.client.post(
            self.url,
            data={
                'action': APIKeyForm.ACTION_CHOICES.RESEND_CONFIRM,
                'g-recaptcha-response': 'test',
            },
        )
        assert response.status_code == 302
        assert len(mail.outbox) == 1
        message = mail.outbox[0]
        assert message.to == [self.user.email]
        assert not APIKey.objects.filter(user=self.user).exists()
        confirmation.reload()
        assert not confirmation.confirmed_once  # Still False.
        assert confirmation.token
        token = confirmation.token
        assert token != 'old token'  # This was updated
        expected_url = (
            f'http://testserver/en-US/developers/addon/api/key/?token={token}'
        )
        assert message.subject == 'Confirmation for developer API keys'
        assert expected_url in message.body

    def test_throttling(self):
        confirmation = APIKeyConfirmation.objects.create(
            user=self.user, token='old token', confirmed_once=False
        )
        with time_machine.travel(datetime.now(), tick=False):
            for _x in range(4):
                self._add_fake_throttling_action(
                    view_class=APIKeyForm,
                    url=self.url,
                    user=self.user,
                    remote_addr='1.2.3.4',
                )
        response = self.client.post(
            self.url,
            data={
                'action': APIKeyForm.ACTION_CHOICES.RESEND_CONFIRM,
                'g-recaptcha-response': 'test',
            },
        )
        assert response.status_code == 200
        form = response.context['form']
        assert not form.is_valid()
        assert form.non_field_errors() == [
            'You have submitted this form too many times recently. '
            'Please try again after some time.'
        ]
        confirmation.reload()
        assert confirmation.token == 'old token'  # Hasn't changed.


class TestUpload(UploadMixin, TestCase):
    fixtures = ['base/users']

    def setUp(self):
        super().setUp()
        self.user = UserProfile.objects.get(email='regular@mozilla.com')
        self.client.force_login(self.user)
        self.url = reverse('devhub.upload')
        self.xpi_path = self.file_path('webextension_no_id.xpi')

    def post(self, theme_specific=False, **kwargs):
        with open(self.xpi_path, 'rb') as upload:
            data = {
                'upload': upload,
                'theme_specific': 'True' if theme_specific else 'False',
            }
            return self.client.post(self.url, data, **kwargs)

    def test_submissions_disabled(self):
        self.create_flag('enable-submissions', note=':-(', everyone=False)
        self.client.force_login_with_2fa(self.user)
        response = self.post()
        assert response.status_code == 503
        doc = pq(response.content)
        assert 'Add-on uploads are temporarily unavailable.' in doc.text()
        assert ':-(' in doc.text()

    def test_login_required(self):
        self.client.logout()
        response = self.post()
        assert response.status_code == 302

    def test_create_fileupload(self):
        self.client.force_login_with_2fa(self.user)
        self.post()

        upload = FileUpload.objects.filter().order_by('-created').first()
        assert 'webextension_no_id.xpi' in upload.name
        assert upload.file_path.endswith('.zip')  # and not .xpi!
        # Can't compare the data bit by bit because we're repacking, look
        # inside to check it contains the same thing.
        manifest_data = json.loads(
            zipfile.ZipFile(upload.file_path).read('manifest.json')
        )
        original_manifest_data = json.loads(
            zipfile.ZipFile(self.xpi_path).read('manifest.json')
        )
        assert manifest_data == original_manifest_data

    def test_fileupload_metadata(self):
        self.client.force_login_with_2fa(self.user)
        self.client.force_login(self.user)
        self.post(REMOTE_ADDR='4.8.15.16.23.42')
        upload = FileUpload.objects.get()
        assert upload.user == self.user
        assert upload.source == amo.UPLOAD_SOURCE_DEVHUB
        assert upload.ip_address == '4.8.15.16.23.42'

    def test_fileupload_validation_not_a_xpi_file(self):
        self.client.force_login_with_2fa(self.user)
        self.xpi_path = get_image_path('animated.png')  # not a xpi file.
        self.post()
        upload = FileUpload.objects.filter().order_by('-created').first()
        assert upload.validation
        validation = json.loads(upload.validation)

        assert not validation['success']
        # The current interface depends on this JSON structure:
        assert validation['errors'] == 1
        assert validation['warnings'] == 0
        assert len(validation['messages'])
        msg = validation['messages'][0]
        assert msg['type'] == 'error'
        assert msg['message'] == (
            'Unsupported file type, please upload a supported file (.crx, .xpi, .zip).'
        )
        assert not msg['description']

    def test_redirect(self):
        self.client.force_login_with_2fa(self.user)
        response = self.post()
        upload = FileUpload.objects.get()
        assert upload.channel == amo.CHANNEL_LISTED
        url = reverse('devhub.upload_detail', args=[upload.uuid.hex, 'json'])
        self.assert3xx(response, url)

    def test_not_an_uuid(self):
        url = reverse('devhub.upload_detail', args=['garbage', 'json'])
        response = self.client.get(url)
        assert response.status_code == 404

    @mock.patch('olympia.devhub.tasks.validate')
    def test_upload_unlisted_addon(self, validate_mock):
        """Unlisted addons are validated as "self hosted" addons."""
        self.client.force_login_with_2fa(self.user)
        validate_mock.return_value = json.dumps(amo.VALIDATOR_SKELETON_RESULTS)
        self.url = reverse('devhub.upload_unlisted')
        response = self.post()
        upload = FileUpload.objects.get()
        assert upload.channel == amo.CHANNEL_UNLISTED
        url = reverse('devhub.upload_detail', args=[upload.uuid.hex, 'json'])
        self.assert3xx(response, url)

    def test_upload_extension_in_theme_specific_flow(self):
        self.url = reverse('devhub.upload_unlisted')
        response = self.post(theme_specific=True)
        assert response.status_code == 400
        assert response.json() == {
            'validation': {
                'errors': 1,
                'warnings': 0,
                'notices': 0,
                'success': False,
                'compatibility_summary': {'notices': 0, 'errors': 0, 'warnings': 0},
                'metadata': {'listed': True},
                'messages': [
                    {
                        'tier': 1,
                        'type': 'error',
                        'id': ['validation', 'messages', ''],
                        'message': (
                            'This add-on is not a theme. Use the <a href="http://test'
                            'server/en-US/developers/addon/submit/upload-unlisted">'
                            'Submit a New Add-on</a> page to submit extensions.'
                        ),
                        'description': [],
                        'compatibility_type': None,
                        'extra': True,
                    }
                ],
                'message_tree': {},
                'ending_tier': 5,
            }
        }

    def test_upload_extension_without_2fa(self):
        self.url = reverse('devhub.upload')
        from olympia.accounts.utils import fxa_login_url
        from olympia.amo.templatetags.jinja_helpers import absolutify

        response = self.post()
        expected_url = absolutify(
            fxa_login_url(
                config=settings.FXA_CONFIG['default'],
                state=self.client.session['fxa_state'],
                next_path=reverse('devhub.submit.upload', args=['listed']),
                enforce_2fa=True,
            )
        )
        assert response.status_code == 400
        assert response.json() == {
            'validation': {
                'errors': 1,
                'warnings': 0,
                'notices': 0,
                'success': False,
                'compatibility_summary': {'notices': 0, 'errors': 0, 'warnings': 0},
                'metadata': {'listed': True},
                'messages': [
                    {
                        'tier': 1,
                        'type': 'error',
                        'id': ['validation', 'messages', ''],
                        'message': (
                            f'<a href="{expected_url}">'
                            'Please add two-factor authentication to your account '
                            'to submit extensions.</a>'
                        ),
                        'description': [],
                        'compatibility_type': None,
                        'extra': True,
                    }
                ],
                'message_tree': {},
                'ending_tier': 5,
            }
        }

    def test_upload_theme_without_2fa(self):
        self.xpi_path = os.path.join(
            settings.ROOT, 'src/olympia/devhub/tests/addons/static_theme.zip'
        )
        response = self.post(theme_specific=True)
        upload = FileUpload.objects.get()
        assert upload.channel == amo.CHANNEL_LISTED
        url = reverse('devhub.upload_detail', args=[upload.uuid.hex, 'json'])
        self.assert3xx(response, url)

    def test_upload_for_standalone_validation_without_2fa(self):
        self.url = reverse('devhub.standalone_upload')
        response = self.post()
        upload = FileUpload.objects.get()
        assert upload.channel == amo.CHANNEL_LISTED
        url = reverse('devhub.standalone_upload_detail', args=[upload.uuid.hex])
        self.assert3xx(response, url)


class TestUploadDetail(UploadMixin, TestCase):
    fixtures = ['base/appversion', 'base/users']

    @classmethod
    def setUpTestData(cls):
        versions = {
            '51.0a1',
            amo.DEFAULT_WEBEXT_MIN_VERSION,
            amo.DEFAULT_WEBEXT_MIN_VERSION_ANDROID,
            amo.DEFAULT_WEBEXT_MAX_VERSION,
        }
        for version in versions:
            cls.create_appversion('firefox', version)
            cls.create_appversion('android', version)

    def setUp(self):
        super().setUp()
        self.user = UserProfile.objects.get(email='regular@mozilla.com')
        self.client.force_login(self.user)

    @classmethod
    def create_appversion(cls, application_name, version):
        return AppVersion.objects.get_or_create(
            application=amo.APPS[application_name].id, version=version
        )

    def validation_ok(self):
        return {
            'errors': 0,
            'success': True,
            'warnings': 0,
            'notices': 0,
            'message_tree': {},
            'messages': [],
            'rejected': False,
            'metadata': {},
        }

    def upload_dummy_file(self):
        return self.upload_file(get_image_path('animated.png'))

    def upload_file(self, filename):
        path = (
            os.path.join(
                settings.ROOT, 'src', 'olympia', 'devhub', 'tests', 'addons', filename
            )
            if not filename.startswith('/')
            else filename
        )
        with open(path, 'rb') as f:
            data = f.read()
        upload = FileUpload.from_post(
            [data],
            filename=os.path.basename(filename),
            size=42,
            user=self.user,
            source=amo.UPLOAD_SOURCE_DEVHUB,
            channel=amo.CHANNEL_LISTED,
        )
        validate(upload)

    def test_detail_json(self):
        self.upload_dummy_file()

        upload = FileUpload.objects.get()
        response = self.client.get(
            reverse('devhub.upload_detail', args=[upload.uuid.hex, 'json'])
        )
        assert response.status_code == 200
        data = json.loads(force_str(response.content))

        assert data['validation']['errors'] == 1
        assert data['url'] == (
            reverse('devhub.upload_detail', args=[upload.uuid.hex, 'json'])
        )
        assert data['full_report_url'] == (
            reverse('devhub.upload_detail', args=[upload.uuid.hex])
        )

        # We must have tiers
        assert len(data['validation']['messages'])
        msg = data['validation']['messages'][0]
        assert msg['tier'] == 1

    def test_upload_detail_for_version(self):
        user = UserProfile.objects.get(email='regular@mozilla.com')
        addon = addon_factory()
        addon.addonuser_set.create(user=user)
        self.upload_dummy_file()

        upload = FileUpload.objects.get()
        response = self.client.get(
            reverse(
                'devhub.upload_detail_for_version', args=[addon.slug, upload.uuid.hex]
            )
        )
        assert response.status_code == 200

    def test_upload_detail_for_version_not_an_uuid(self):
        user = UserProfile.objects.get(email='regular@mozilla.com')
        addon = addon_factory()
        addon.addonuser_set.create(user=user)
        url = reverse('devhub.upload_detail_for_version', args=[addon.slug, 'garbage'])
        response = self.client.get(url)
        assert response.status_code == 404

    def test_upload_detail_for_version_wrong_user(self):
        user = UserProfile.objects.get(email='regular@mozilla.com')
        addon = addon_factory()
        addon.addonuser_set.create(user=user)
        self.upload_dummy_file()
        upload = FileUpload.objects.get()
        self.client.force_login(user_factory())

        response = self.client.get(
            reverse(
                'devhub.upload_detail_for_version', args=[addon.slug, upload.uuid.hex]
            )
        )
        assert response.status_code == 403

    def test_upload_detail_for_version_unlisted(self):
        user = UserProfile.objects.get(email='regular@mozilla.com')
        addon = addon_factory(version_kw={'channel': amo.CHANNEL_UNLISTED})
        addon.addonuser_set.create(user=user)
        self.upload_dummy_file()

        upload = FileUpload.objects.get()
        response = self.client.get(
            reverse(
                'devhub.upload_detail_for_version', args=[addon.slug, upload.uuid.hex]
            )
        )
        assert response.status_code == 200

    def test_upload_detail_for_version_deleted(self):
        user = UserProfile.objects.get(email='regular@mozilla.com')
        addon = addon_factory()
        addon.addonuser_set.create(user=user)
        addon.delete()
        self.upload_dummy_file()

        upload = FileUpload.objects.get()
        response = self.client.get(
            reverse(
                'devhub.upload_detail_for_version', args=[addon.slug, upload.uuid.hex]
            )
        )
        assert response.status_code == 404

    def test_detail_view(self):
        self.upload_dummy_file()
        upload = FileUpload.objects.filter().order_by('-created').first()
        response = self.client.get(
            reverse('devhub.upload_detail', args=[upload.uuid.hex])
        )
        assert response.status_code == 200
        doc = pq(response.content)
        expected = 'Validation Results for animated.png'
        assert doc('header h2').text() == expected

        suite = doc('#addon-validator-suite')
        expected = reverse('devhub.standalone_upload_detail', args=[upload.uuid.hex])
        assert suite.attr('data-validateurl') == expected

    def test_not_an_uuid_standalone_upload_detail(self):
        url = reverse('devhub.standalone_upload_detail', args=['garbage'])
        response = self.client.get(url)
        assert response.status_code == 404

    def test_wrong_user(self):
        self.upload_dummy_file()
        upload = FileUpload.objects.filter().order_by('-created').first()
        self.client.force_login(user_factory())
        response = self.client.get(
            reverse('devhub.upload_detail', args=[upload.uuid.hex])
        )
        assert response.status_code == 403

        response = self.client.get(
            reverse('devhub.standalone_upload_detail', args=[upload.uuid.hex])
        )
        assert response.status_code == 403

    def test_no_servererror_on_missing_version(self):
        """https://github.com/mozilla/addons-server/issues/3779

        addons-linter adds proper errors when the version is missing
        but we shouldn't fail on that but properly show the validation
        results.
        """
        self.upload_file('valid_webextension_no_version.xpi')
        upload = FileUpload.objects.get()
        response = self.client.get(
            reverse('devhub.upload_detail', args=[upload.uuid.hex, 'json'])
        )
        data = json.loads(force_str(response.content))
        messages = [
            (m['message'], m.get('type') == 'error')
            for m in data['validation']['messages']
        ]
        expected = [
            ('"/" must have required property \'version\'', True),
            ('The version string should be simplified.', True),
        ]
        assert messages == expected

    @mock.patch('olympia.devhub.tasks.run_addons_linter')
    def test_not_a_valid_xpi(self, run_addons_linter_mock):
        run_addons_linter_mock.return_value = self.validation_ok()
        self.upload_file('unopenable.xpi')
        # We never even reach the linter (we can't: because we're repacking
        # zip files, we should raise an error if the zip is invalid before
        # calling the linter, even though the linter has a perfectly good error
        # message for this kind of situation).
        assert not run_addons_linter_mock.called
        upload = FileUpload.objects.get()
        response = self.client.get(
            reverse('devhub.upload_detail', args=[upload.uuid.hex, 'json'])
        )
        data = json.loads(force_str(response.content))
        message = [
            (m['message'], m.get('fatal', False))
            for m in data['validation']['messages']
        ]
        # We do raise a specific error message explaining that the archive is
        # not valid instead of a generic exception.
        assert message == [
            ('Invalid or corrupt add-on file.', True),
        ]

    @mock.patch('olympia.devhub.tasks.run_addons_linter')
    def test_invalid_zip_file(self, run_addons_linter_mock):
        run_addons_linter_mock.return_value = self.validation_ok()
        self.upload_file(
            '../../../files/fixtures/files/archive-with-invalid-chars-in-filenames.zip'
        )
        # We never even reach the linter (we can't: because we're repacking zip
        # files, we should raise an error if the zip is invalid before calling
        # the linter, even though the linter has a perfectly good error message
        # for this kind of situation).
        assert not run_addons_linter_mock.called
        upload = FileUpload.objects.get()
        response = self.client.get(
            reverse('devhub.upload_detail', args=[upload.uuid.hex, 'json'])
        )
        data = json.loads(force_str(response.content))
        message = [
            (m['message'], m.get('fatal', False))
            for m in data['validation']['messages']
        ]
        assert message == [('Invalid file name in archive: path\\to\\file.txt', False)]

    @mock.patch('olympia.devhub.tasks.run_addons_linter')
    def test_experiment_xpi_allowed(self, run_addons_linter_mock):
        user = UserProfile.objects.get(email='regular@mozilla.com')
        self.grant_permission(user, amo.permissions.EXPERIMENTS_SUBMIT)
        run_addons_linter_mock.return_value = self.validation_ok()
        self.upload_file(
            '../../../files/fixtures/files/experiment_inside_webextension.xpi'
        )
        upload = FileUpload.objects.get()
        response = self.client.get(
            reverse('devhub.upload_detail', args=[upload.uuid.hex, 'json'])
        )
        data = json.loads(force_str(response.content))
        assert data['validation']['messages'] == []

    @mock.patch('olympia.devhub.tasks.run_addons_linter')
    def test_experiment_xpi_not_allowed(self, run_addons_linter_mock):
        run_addons_linter_mock.return_value = self.validation_ok()
        self.upload_file(
            '../../../files/fixtures/files/experiment_inside_webextension.xpi'
        )
        upload = FileUpload.objects.get()
        response = self.client.get(
            reverse('devhub.upload_detail', args=[upload.uuid.hex, 'json'])
        )
        data = json.loads(force_str(response.content))
        assert data['validation']['messages'] == [
            {
                'tier': 1,
                'message': 'You cannot submit this type of add-on',
                'fatal': True,
                'type': 'error',
            }
        ]

    @mock.patch('olympia.devhub.tasks.run_addons_linter')
    def test_restricted_guid_addon_allowed(self, run_addons_linter_mock):
        self.grant_permission(self.user, amo.permissions.SYSTEM_ADDON_SUBMIT)
        run_addons_linter_mock.return_value = self.validation_ok()
        self.upload_file(self.file_fixture_path('mozilla_guid.xpi'))
        upload = FileUpload.objects.get()
        response = self.client.get(
            reverse('devhub.upload_detail', args=[upload.uuid.hex, 'json'])
        )
        data = json.loads(force_str(response.content))
        assert data['validation']['messages'] == []

    @mock.patch('olympia.devhub.tasks.run_addons_linter')
    def test_restricted_guid_addon_not_allowed(self, run_addons_linter_mock):
        run_addons_linter_mock.return_value = self.validation_ok()
        self.upload_file(self.file_fixture_path('mozilla_guid.xpi'))
        upload = FileUpload.objects.get()
        response = self.client.get(
            reverse('devhub.upload_detail', args=[upload.uuid.hex, 'json'])
        )
        data = json.loads(force_str(response.content))
        assert data['validation']['messages'] == [
            {
                'tier': 1,
                'message': (
                    'You cannot submit an add-on using an ID ending with this suffix'
                ),
                'fatal': True,
                'type': 'error',
            }
        ]

    @mock.patch('olympia.devhub.tasks.run_addons_linter')
    @mock.patch('olympia.files.utils.get_signer_organizational_unit_name')
    def test_mozilla_signed_allowed(self, get_signer_mock, run_addons_linter_mock):
        self.grant_permission(self.user, amo.permissions.SYSTEM_ADDON_SUBMIT)
        run_addons_linter_mock.return_value = self.validation_ok()
        get_signer_mock.return_value = 'Mozilla Extensions'
        self.upload_file(self.file_fixture_path('webextension_signed_already.xpi'))
        upload = FileUpload.objects.get()
        response = self.client.get(
            reverse('devhub.upload_detail', args=[upload.uuid.hex, 'json'])
        )
        data = json.loads(force_str(response.content))
        assert data['validation']['messages'] == []

    @mock.patch('olympia.files.utils.get_signer_organizational_unit_name')
    def test_mozilla_signed_not_allowed_not_allowed(self, get_signer_mock):
        get_signer_mock.return_value = 'Mozilla Extensions'
        self.upload_file(self.file_fixture_path('webextension_signed_already.xpi'))
        upload = FileUpload.objects.get()
        response = self.client.get(
            reverse('devhub.upload_detail', args=[upload.uuid.hex, 'json'])
        )
        data = json.loads(force_str(response.content))
        # There should be an error as verified below and a warning about the
        # use of `applications` instead of `browser_specific_settings` (which
        # is now deprecated).
        assert len(data['validation']['messages']) == 2
        assert data['validation']['messages'][0] == {
            'tier': 1,
            'message': 'You cannot submit a Mozilla Signed Extension',
            'fatal': True,
            'type': 'error',
        }

    @mock.patch('olympia.devhub.tasks.run_addons_linter')
    def test_system_addon_update_allowed(self, run_addons_linter_mock):
        """Updates to system addons are allowed from anyone."""
        addon = addon_factory(guid='systemaddon@mozilla.org')
        AddonUser.objects.create(addon=addon, user=self.user)
        run_addons_linter_mock.return_value = self.validation_ok()
        self.upload_file(self.file_fixture_path('mozilla_guid.xpi'))
        upload = FileUpload.objects.get()
        response = self.client.get(
            reverse(
                'devhub.upload_detail_for_version', args=[addon.slug, upload.uuid.hex]
            )
        )
        data = json.loads(force_str(response.content))
        assert data['validation']['messages'] == []

    def test_no_redirect_for_metadata(self):
        addon = addon_factory(status=amo.STATUS_NULL)
        AddonCategory.objects.filter(addon=addon).delete()
        addon.addonuser_set.create(user=self.user)
        self.upload_dummy_file()

        upload = FileUpload.objects.get()
        response = self.client.get(
            reverse(
                'devhub.upload_detail_for_version', args=[addon.slug, upload.uuid.hex]
            )
        )
        assert response.status_code == 200


def assert_json_error(request, field, msg):
    assert request.status_code == 400
    assert request['Content-Type'] == 'application/json'
    field = '__all__' if field is None else field
    content = json.loads(request.content)
    assert field in content, f'{field!r} not in {content!r}'
    assert content[field] == [msg]


def assert_json_field(request, field, msg):
    assert request.status_code == 200
    assert request['Content-Type'] == 'application/json'
    content = json.loads(request.content)
    assert field in content, f'{field!r} not in {content!r}'
    assert content[field] == msg


class TestVersionXSS(TestCase):
    fixtures = ['base/users', 'base/addon_3615']

    def setUp(self):
        super().setUp()
        self.version = Addon.objects.get(id=3615).current_version
        self.client.force_login(UserProfile.objects.get(email='del@icio.us'))

    def test_unique_version_num(self):
        # Can't use a "/" to close the tag, as we're doing a get_url_path on
        # it, which uses addons.versions, which consumes up to the first "/"
        # encountered.
        self.version.update(version='<script>alert("Happy XSS-Xmas");<script>')
        response = self.client.get(reverse('devhub.addons'))
        assert response.status_code == 200
        assert b'<script>alert' not in response.content
        assert b'&lt;script&gt;alert' in response.content


class TestDeleteAddon(TestCase):
    fixtures = ['base/users', 'base/addon_3615']

    def setUp(self):
        super().setUp()
        self.addon = Addon.objects.get(id=3615)
        self.url = self.addon.get_dev_url('delete')
        self.client.force_login(UserProfile.objects.get(email='admin@mozilla.com'))

    def test_bad_password(self):
        response = self.client.post(self.url, {'slug': 'nope'})
        self.assert3xx(response, self.addon.get_dev_url('versions'))
        assert response.context['title'] == (
            'URL name was incorrect. Add-on was not deleted.'
        )
        assert Addon.objects.count() == 1

    def test_success(self):
        response = self.client.post(self.url, {'slug': 'a3615'})
        self.assert3xx(response, reverse('devhub.addons'))
        assert response.context['title'] == 'Add-on deleted.'
        assert Addon.objects.count() == 0


class TestRequestReview(TestCase):
    fixtures = ['base/users']

    def setUp(self):
        super().setUp()
        self.addon = addon_factory()
        self.version = self.addon.find_latest_version(channel=amo.CHANNEL_LISTED)
        self.redirect_url = self.addon.get_dev_url('versions')
        self.public_url = reverse('devhub.request-review', args=[self.addon.slug])
        self.client.force_login(UserProfile.objects.get(email='admin@mozilla.com'))

    def get_addon(self):
        return Addon.objects.get(id=self.addon.id)

    def get_version(self):
        return Version.objects.get(pk=self.version.id)

    def check_400(self, url):
        response = self.client.post(url)
        assert response.status_code == 400

    def test_public(self):
        self.addon.update(status=amo.STATUS_APPROVED)
        self.check_400(self.public_url)

    @mock.patch('olympia.addons.models.Addon.has_complete_metadata')
    def test_renominate_for_full_review(self, mock_has_complete_metadata):
        # When a version is rejected, the addon is disabled.
        # The author must upload a new version and re-nominate.
        # Renominating the same version resets the due date.
        mock_has_complete_metadata.return_value = True
        self.version.needshumanreview_set.create()
        orig_date = datetime.now() - timedelta(days=30)
        # Pretend it was due in the past:
        self.version.update(due_date=orig_date)
        self.version.file.update(status=amo.STATUS_DISABLED)
        self.addon.update_status()
        response = self.client.post(self.public_url)
        self.assert3xx(response, self.redirect_url)
        assert self.get_addon().status == amo.STATUS_NOMINATED
        version = self.get_version()
        assert version.due_date
        assert version.due_date.timetuple()[0:5] != (orig_date.timetuple()[0:5])


class TestRedirects(TestCase):
    fixtures = ['base/users', 'base/addon_3615']

    def setUp(self):
        super().setUp()
        self.base = reverse('devhub.index')
        self.client.force_login(UserProfile.objects.get(email='admin@mozilla.com'))
        self.user = UserProfile.objects.get(email='admin@mozilla.com')
        self.user.update(last_login_ip='192.168.1.1')

    def test_edit(self):
        url = self.base + 'addon/edit/3615'
        response = self.client.get(url, follow=True)
        self.assert3xx(response, reverse('devhub.addons.edit', args=['a3615']), 301)

        url = self.base + 'addon/edit/3615/'
        response = self.client.get(url, follow=True)
        self.assert3xx(response, reverse('devhub.addons.edit', args=['a3615']), 301)

    def test_status(self):
        url = self.base + 'addon/status/3615'
        response = self.client.get(url, follow=True)
        self.assert3xx(response, reverse('devhub.addons.versions', args=['a3615']), 301)

    def test_versions(self):
        url = self.base + 'versions/3615'
        response = self.client.get(url, follow=True)
        self.assert3xx(response, reverse('devhub.addons.versions', args=['a3615']), 301)

    def test_lwt_submit_redirects_to_theme_submit(self):
        url = reverse('devhub.submit.theme.old_lwt_flow')
        response = self.client.get(url, follow=True)
        self.assert3xx(response, reverse('devhub.submit.theme.distribution'), 302)


class TestHasCompleteMetadataRedirects(TestCase):
    """Make sure Addons that are not complete in some way are correctly
    redirected to the right view (and don't end up in a redirect loop)."""

    fixtures = ['base/users', 'base/addon_3615']

    def setUp(self):
        super().setUp()
        self.f = mock.Mock()
        self.f.__name__ = 'function'
        self.request = RequestFactory().get('developers/addon/a3615/edit')
        self.request.user = UserProfile.objects.get(email='admin@mozilla.com')
        self.addon = Addon.objects.get(id=3615)
        self.addon.current_version.file.update(status=amo.STATUS_AWAITING_REVIEW)
        self.addon.update(status=amo.STATUS_NULL)
        self.addon = Addon.objects.get(id=3615)
        assert self.addon.has_complete_metadata(), self.addon.get_required_metadata()
        assert not self.addon.should_redirect_to_submit_flow()
        # We need to be logged in for any redirection into real views.
        self.client.force_login(UserProfile.objects.get(email='admin@mozilla.com'))

    def _test_redirect(self):
        func = dev_required(self.f)
        response = func(self.request, addon_id='a3615')
        assert not self.f.called
        assert response.status_code == 302
        assert response['Location'] == ('/en-US/developers/addon/a3615/submit/details')
        # Check the redirection doesn't redirect also.
        redirection = self.client.get(response['Location'])
        assert redirection.status_code == 200

    def test_default(self):
        func = dev_required(self.f)
        func(self.request, addon_id='a3615')
        # Don't redirect if there is no metadata to collect.
        assert self.f.called

    def test_no_summary(self):
        delete_translation(self.addon, 'summary')
        self._test_redirect()

    def test_no_license(self):
        self.addon.current_version.update(license=None)
        self._test_redirect()

    def test_no_license_no_summary(self):
        self.addon.current_version.update(license=None)
        delete_translation(self.addon, 'summary')
        self._test_redirect()


class TestDocs(TestCase):
    def test_doc_urls(self):
        assert '/en-US/developers/docs/' == reverse('devhub.docs', args=[])
        assert '/en-US/developers/docs/te' == reverse('devhub.docs', args=['te'])
        assert '/en-US/developers/docs/te/st' == reverse('devhub.docs', args=['te/st'])

        self.client.force_login_with_2fa(user_factory(read_dev_agreement=None))
        response = self.client.get(reverse('devhub.submit.agreement'))
        doc = pq(response.content)

        # Extract the last part of the docs URL path as the "name" for each link.
        links = [
            a.attr['href'].rstrip('/').split('/developers/docs/', 1)[-1] or ''
            for a in doc('a').items()
            if '/developers/docs/' in a.attr['href']
        ]

        assert len(links) == 3

        urls = [
            # None link
            (reverse('devhub.docs'), 301),
            # Valid links
            *[(reverse('devhub.docs', args=[link]), 301) for link in links],
            # Invalid links
            (reverse('devhub.docs', args=['fake-page']), 404),
            *[(reverse('devhub.docs', args=[f'fake-{link}']), 404) for link in links],
        ]

        index = reverse('devhub.index')

        for [url, status_code] in urls:
            response = self.client.get(url)
            assert response.status_code == status_code

            if status_code == 301:
                assert 'utm_referrer=amo' in response.url

            if status_code == 302:  # Redirect to the index page
                self.assert3xx(response, index)


class TestRemoveLocale(TestCase):
    fixtures = ['base/users', 'base/addon_3615']

    def setUp(self):
        super().setUp()
        self.addon = Addon.objects.get(id=3615)
        self.url = reverse('devhub.addons.remove-locale', args=['a3615'])
        self.client.force_login(UserProfile.objects.get(email='del@icio.us'))

    def test_bad_request(self):
        response = self.client.post(self.url)
        assert response.status_code == 400

    def test_success(self):
        self.addon.name = {'en-US': 'woo', 'el': 'yeah'}
        self.addon.save()
        self.addon.remove_locale('el')
        qs = Translation.objects.filter(localized_string__isnull=False).values_list(
            'locale', flat=True
        )
        response = self.client.post(self.url, {'locale': 'el'})
        assert response.status_code == 200
        assert sorted(qs.filter(id=self.addon.name_id)) == ['en-US']

    def test_delete_default_locale(self):
        response = self.client.post(self.url, {'locale': self.addon.default_locale})
        assert response.status_code == 400

    def test_remove_version_locale(self):
        version = self.addon.versions.all()[0]
        version.release_notes = {'fr': 'oui'}
        version.save()

        self.client.post(self.url, {'locale': 'fr'})
        res = self.client.get(
            reverse('devhub.versions.edit', args=[self.addon.slug, version.pk])
        )
        doc = pq(res.content)
        # There's 2 fields, one for en-us, one for init.
        assert len(doc('div.trans textarea')) == 2


class TestXssOnAddonName(amo.tests.TestXss):
    def test_devhub_feed_page(self):
        url = reverse('devhub.feed', args=[self.addon.slug])
        self.assertNameAndNoXSS(url)

    def test_devhub_addon_edit_page(self):
        url = reverse('devhub.addons.edit', args=[self.addon.slug])
        self.assertNameAndNoXSS(url)

    def test_devhub_version_edit_page(self):
        url = reverse(
            'devhub.versions.edit',
            args=[self.addon.slug, self.addon.current_version.id],
        )
        self.assertNameAndNoXSS(url)

    def test_devhub_version_list_page(self):
        url = reverse('devhub.addons.versions', args=[self.addon.slug])
        self.assertNameAndNoXSS(url)


@pytest.mark.django_db
def test_get_next_version_number():
    addon = addon_factory(version_kw={'version': '1.0'})
    # Easy case - 1.0 to 2.0
    assert get_next_version_number(addon) == '2.0'
    # version numbers without minor numbers should be okay too.
    version_factory(addon=addon, version='2')
    assert get_next_version_number(addon) == '3.0'
    # We just iterate the major version number
    addon.current_version.update(version='34.45.0a1pre')
    addon.current_version.save()
    assert get_next_version_number(addon) == '35.0'
    # "Take" 35.0
    version_factory(
        addon=addon, version='35.0', file_kw={'status': amo.STATUS_DISABLED}
    )
    assert get_next_version_number(addon) == '36.0'
    # And 36.0, even though it's deleted.
    version_factory(addon=addon, version='36.0').delete()
    assert addon.current_version.version == '34.45.0a1pre'
    assert get_next_version_number(addon) == '37.0'


class TestThemeBackgroundImage(TestCase):
    def setUp(self):
        user = user_factory(email='regular@mozilla.com')
        self.client.force_login(UserProfile.objects.get(email='regular@mozilla.com'))
        self.addon = addon_factory(
            users=[user],
            type=amo.ADDON_STATICTHEME,
            file_kw={
                'filename': os.path.join(
                    settings.ROOT, 'src/olympia/devhub/tests/addons/static_theme.zip'
                )
            },
        )
        self.url = reverse(
            'devhub.submit.version.previous_background',
            args=[self.addon.slug, 'listed'],
        )

    def test_wrong_user(self):
        user_factory(email='irregular@mozilla.com')
        self.client.force_login(UserProfile.objects.get(email='irregular@mozilla.com'))
        response = self.client.post(self.url, follow=True)
        assert response.status_code == 403

    def test_no_header_image(self):
        self.addon.current_version.file.update(file='')
        response = self.client.post(self.url, follow=True)
        assert response.status_code == 200
        data = json.loads(force_str(response.content))
        assert data == {}

    def test_header_image(self):
        response = self.client.post(self.url, follow=True)
        assert response.status_code == 200
        data = json.loads(force_str(response.content))
        assert data
        assert len(data.items()) == 1
        assert 'weta.png' in data
        assert len(data['weta.png']) == 168596  # base64-encoded size


class TestLogout(UserViewBase):
    def test_success(self):
        user = UserProfile.objects.get(email='jbalogh@mozilla.com')
        self.client.force_login(user)
        assert user.auth_id
        response = self.client.get(reverse('devhub.index'), follow=True)
        assert pq(response.content)('li a.avatar').attr('href') == (user.get_url_path())
        assert pq(response.content)('li a.avatar img').attr('src') == (user.picture_url)

        response = self.client.get('/en-US/developers/logout', follow=False)
        self.assert3xx(response, '/en-US/firefox/', status_code=302)
        response = self.client.get(reverse('devhub.index'), follow=True)
        assert not pq(response.content)('li a.avatar')
        user.reload()
        assert not user.auth_id

    def test_redirect(self):
        self.client.force_login(UserProfile.objects.get(email='jbalogh@mozilla.com'))
        self.client.get(reverse('devhub.index'), follow=True)
        # Just picking a random target URL that works without auth and won't redirect
        # itself.
        url = reverse('version.json')
        response = self.client.get(
            urlparams(reverse('devhub.logout'), to=url), follow=True
        )
        self.assert3xx(response, url, status_code=302)

        # Test an invalid domain
        url = urlparams(
            reverse('devhub.logout'), to='/__version__', domain='http://evil.com'
        )
        response = self.client.get(url, follow=False)
        self.assert3xx(response, '/__version__', status_code=302)

    def test_session_cookie_deleted_on_logout(self):
        self.client.force_login(UserProfile.objects.get(email='jbalogh@mozilla.com'))
        response = self.client.get(reverse('devhub.logout'))
        cookie = response.cookies[settings.SESSION_COOKIE_NAME]
        cookie_date_string = 'Thu, 01 Jan 1970 00:00:00 GMT'
        assert cookie.value == ''
        # in django2.1+ changed to django.utils.http.http_date from cookie_date
        assert cookie['expires'].replace('-', ' ') == cookie_date_string


class TestStatsLinksInManageMySubmissionsPage(TestCase):
    def setUp(self):
        super().setUp()

        self.user = user_factory()
        self.addon = addon_factory(users=[self.user])
        self.url = reverse('devhub.addons')
        self.client.force_login(self.user)

    def test_link_to_stats(self):
        response = self.client.get(self.url)

        assert reverse('stats.overview', args=[self.addon.slug]) in str(
            response.content
        )

    def test_link_to_stats_for_addon_disabled_by_user(self):
        self.addon.update(disabled_by_user=True)

        response = self.client.get(self.url)

        assert reverse('stats.overview', args=[self.addon.slug]) in str(
            response.content
        )

    def test_link_to_stats_for_unlisted_addon(self):
        self.change_channel_for_addon(self.addon, amo.CHANNEL_UNLISTED)

        response = self.client.get(self.url)

        assert reverse('stats.overview', args=[self.addon.slug]) in str(
            response.content
        )

    def test_no_link_for_addon_disabled_by_mozilla(self):
        self.addon.update(status=amo.STATUS_DISABLED)

        self.change_channel_for_addon(self.addon, amo.CHANNEL_UNLISTED)

        response = self.client.get(self.url)

        assert reverse('stats.overview', args=[self.addon.slug]) not in str(
            response.content
        )

    def test_link_to_stats_for_langpacks(self):
        self.addon.update(type=amo.ADDON_LPAPP)

        response = self.client.get(self.url)

        assert reverse('stats.overview', args=[self.addon.slug]) in str(
            response.content
        )

    def test_link_to_stats_for_dictionaries(self):
        self.addon.update(type=amo.ADDON_DICT)

        response = self.client.get(self.url)

        assert reverse('stats.overview', args=[self.addon.slug]) in str(
            response.content
        )


@override_switch('suppressed-email', active=True)
class TestVerifyEmail(TestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse('devhub.email_verification')
        self.user_profile = user_factory()
        self.client.force_login(self.user_profile)

    def with_suppressed_email(self):
        self.suppressed_email = SuppressedEmail.objects.create(
            email=self.user_profile.email
        )

    def with_email_verification(self):
        self.with_suppressed_email()
        self.email_verification = SuppressedEmailVerification.objects.create(
            suppressed_email=self.suppressed_email
        )

    @override_switch('suppressed-email', active=False)
    def test_waffle_switch_disabled(self):
        self.assert3xx(self.client.get(self.url), reverse('devhub.addons'))

    @override_switch('suppressed-email', active=False)
    def test_waffle_switch_disabled_suppressed_email(self):
        self.with_suppressed_email()

        self.assert3xx(self.client.get(self.url), reverse('devhub.addons'))

    @override_switch('suppressed-email', active=False)
    def test_waffle_switch_disabled_email_verification(self):
        self.with_email_verification()

        self.assert3xx(self.client.get(self.url), reverse('devhub.addons'))

    @mock.patch('olympia.devhub.views.send_suppressed_email_confirmation')
    def test_post_existing_verification(self, send_suppressed_email_confirmation_mock):
        self.with_email_verification()
        send_suppressed_email_confirmation_mock.delay.return_value = None
        old_verification = self.email_verification
        response = self.client.post(self.url)

        self.assert3xx(response, reverse('devhub.email_verification'))
        assert self.user_profile.reload().email_verification
        assert not SuppressedEmailVerification.objects.filter(
            pk=old_verification.pk
        ).exists()

    @mock.patch('olympia.devhub.views.send_suppressed_email_confirmation')
    def test_post_new_verification(self, send_suppressed_email_confirmation_mock):
        self.with_suppressed_email()
        send_suppressed_email_confirmation_mock.delay.return_value = None
        response = self.client.post(self.url)

        self.assert3xx(response, reverse('devhub.email_verification'))
        assert self.user_profile.reload().email_verification

    def test_post_already_verified(self):
        response = self.client.post(self.url)

        self.assert3xx(response, reverse('devhub.email_verification'))
        assert not self.user_profile.reload().suppressed_email

    def test_get_hide_suppressed_email_snippet(self):
        """
        on verification page, do not show the suppressed email snippet
        """
        response = self.client.get(self.url)
        doc = pq(response.content)
        assert doc('#suppressed-email').length == 0

    @mock.patch('olympia.devhub.views.check_suppressed_email_confirmation')
    def test_get_confirmation_complete(self, mock_check_emails):
        mock_check_emails.return_value = []
        self.with_email_verification()
        code = self.email_verification.confirmation_code
        url = f'{self.url}?code={code}'

        assert not self.email_verification.is_expired

        response = self.client.get(url)

        assert len(mail.outbox) == 1
        assert 'Your email address has been verified' in mail.outbox[0].body
        self.assert3xx(response, reverse('devhub.email_verification'))

    @mock.patch('olympia.devhub.views.check_suppressed_email_confirmation')
    def test_get_confirmation_complete_with_timeout(self, mock_check_emails):
        mock_check_emails.return_value = []
        self.with_email_verification()
        code = self.email_verification.confirmation_code
        url = f'{self.url}?code={code}'

        assert not self.email_verification.is_expired
        assert not self.email_verification.is_timedout

        with time_machine.travel(
            self.email_verification.created, tick=False
        ) as frozen_time:
            frozen_time.shift(timedelta(minutes=10, seconds=1))
            response = self.client.get(url)

            assert len(mail.outbox) == 1
            assert 'Your email address has been verified' in mail.outbox[0].body
            self.assert3xx(response, reverse('devhub.email_verification'))

    def test_get_email_verified(self):
        response = self.client.get(self.url)
        doc = pq(response.content)

        assert 'Your email address' in doc.text()

    def test_get_email_suppressed(self):
        self.with_suppressed_email()
        response = self.client.get(self.url)
        doc = pq(response.content)

        assert 'Please verify your email' in doc.text()
        assert 'Verify email' in doc.text()

    @mock.patch('olympia.devhub.views.check_suppressed_email_confirmation')
    def test_get_verification_expired(self, mock_check_emails):
        mock_check_emails.return_value = []
        self.with_email_verification()

        with time_machine.travel(
            self.email_verification.created, tick=False
        ) as frozen_time:
            frozen_time.shift(timedelta(days=31))

            self.client.force_login(self.user_profile)
            response = self.client.get(self.url)
            doc = pq(response.content)

            assert 'Could not verify email address.' in doc.text()
            assert 'Send another email' in doc.text()

    @mock.patch('olympia.devhub.views.check_suppressed_email_confirmation')
    def test_get_verification_pending_without_emails(self, mock_check_emails):
        mock_check_emails.return_value = []
        self.with_email_verification()
        response = self.client.get(self.url)
        doc = pq(response.content)

        assert 'We are sending an email to you' in doc.text()
        assert 'Refresh results' in doc.text()

    @mock.patch('olympia.devhub.views.check_suppressed_email_confirmation')
    def test_get_verification_pending_with_emails(self, mock_check_emails):
        mock_check_emails.return_value = [
            {'status': 'Delivered', 'subject': 'subject', 'from': 'from', 'to': 'to'}
        ]
        self.with_email_verification()
        response = self.client.get(self.url)
        doc = pq(response.content)

        assert (
            'The table below shows all emails we have attempted to send to you'
        ) in doc.text()
        assert 'Delivered' in doc.text()
        assert 'subject' in doc.text()
        assert 'from' in doc.text()
        assert 'to' in doc.text()
        assert 'Refresh results' in doc.text()

    @mock.patch('olympia.devhub.views.check_suppressed_email_confirmation')
    def test_get_verification_timedout(self, mock_check_emails):
        mock_check_emails.return_value = []
        self.with_email_verification()

        with time_machine.travel(
            self.email_verification.created, tick=False
        ) as frozen_time:
            frozen_time.shift(timedelta(minutes=10, seconds=31))

            assert self.email_verification.is_timedout

            response = self.client.get(self.url)
            doc = pq(response.content)

            assert 'It is taking longer than expected' in doc.text()
            assert 'Send another email' in doc.text()

            assert 'If you encounter issues' in doc.text()
            support_link = doc('a:contains("troubleshooting suggestions")')
            assert (
                '/documentation/publish/developer-accounts/#email-issues'
                '?utm_source=addons.mozilla.org&utm_medium=referral'
                '&utm_content=devhub' in support_link.attr('href')
            )

    @mock.patch('olympia.devhub.views.check_suppressed_email_confirmation')
    def test_get_verification_delivered(self, mock_check_suppressed):
        mock_check_suppressed.return_value = []
        self.with_email_verification()
        self.email_verification.status = (
            SuppressedEmailVerification.STATUS_CHOICES.DELIVERED
        )
        self.email_verification.save()
        response = self.client.get(self.url)
        doc = pq(response.content)

        assert 'An email with a confirmation link has been sent' in doc.text()
        assert 'The table below shows all emails ' not in doc.text()

    @mock.patch('olympia.devhub.views.check_suppressed_email_confirmation')
    def test_get_confirmation_invalid(self, mock_check_emails):
        mock_check_emails.return_value = []
        self.with_email_verification()
        code = 'invalid'
        url = f'{self.url}?code={code}'
        response = self.client.get(url)
        doc = pq(response.content)

        assert (
            'The provided code is invalid, unauthorized, expired or incomplete.'
            in doc.text()
        )
        assert 'Send another email' in doc.text()


@override_switch('enable_dev_experience_survey', active=True)
class TestSurvey(TestCase):
    def setUp(self):
        super().setUp()
        self.survey_id = amo.DEV_EXP_SURVEY_ALCHEMER_ID
        self.url = reverse('devhub.addons')
        self.user = user_factory()

    def test_survey_response(self):
        url = reverse('devhub.survey_response', kwargs={'survey_id': self.survey_id})

        response = self.client.get(url)
        assert isinstance(response, HttpResponseNotAllowed)

        self.client.post(url)
        assert not SurveyResponse.objects.all()

        self.client.force_login(self.user)
        self.client.post(url)
        assert SurveyResponse.objects.get(user=self.user, survey_id=self.survey_id)

    def test_dev_exp_survey_banner(self):
        # non-authenticated users should not see the banner.
        response = self.client.post(self.url, follow=True)
        assert b'Take our quick survey' not in response.content

        # neither should users without an addon
        self.client.force_login(self.user)
        response = self.client.post(self.url, follow=True)
        assert b'Take our quick survey' not in response.content

        # nor users with addons updated >30 days ago
        self.addon = addon_factory(users=[self.user])
        self.addon.last_updated = timezone.now() - timedelta(days=31)
        self.addon.save()
        response = self.client.post(self.url, follow=True)
        assert b'Take our quick survey' not in response.content

        # users who've updated an addon <30 days should be
        # should be able to see the banner initially
        self.addon.last_updated = timezone.now() - timedelta(days=29)
        self.addon.save()
        response = self.client.post(self.url, follow=True)
        assert b'Take our quick survey' in response.content

        # but not once they've responded or dismissed the banner
        instance = SurveyResponse.objects.create(
            user=self.user, survey_id=self.survey_id
        )
        response = self.client.post(self.url, follow=True)
        assert b'Take our quick survey' not in response.content

        # unless they last did so >180 days ago
        instance.date_responded = timezone.now() - timedelta(days=181)
        instance.save()
        response = self.client.post(self.url, follow=True)
        assert b'Take our quick survey' in response.content

    @override_switch('enable_dev_experience_survey', active=False)
    def test_survey_waffle(self):
        # survey banner should not appear if waffle is inactive
        self.client.force_login(self.user)
        self.addon = addon_factory(users=[self.user])
        response = self.client.post(self.url, follow=True)
        assert b'Take our quick survey' not in response.content

    @override_flag('pinguino-switch', active=True)
    def test_pinguino_switch_back_survey_not_shown_if_cookie_is_enabled_or_missing(
        self,
    ):
        self.survey_id = amo.PINGUINO_SWITCH_BACK_SURVEY_ALCHEMER_ID
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        assert str(
            amo.ACTIVE_SURVEYS[self.survey_id].callout_text
        ) not in response.content.decode('utf-8')

        self.client.cookies['PINGUINO'] = '1'
        response = self.client.get(self.url)
        assert str(
            amo.ACTIVE_SURVEYS[self.survey_id].callout_text
        ) not in response.content.decode('utf-8')

    @override_flag('pinguino-switch', active=True)
    def test_pinguino_switch_back_survey_shown_if_cookie_is_disabled(self):
        self.survey_id = amo.PINGUINO_SWITCH_BACK_SURVEY_ALCHEMER_ID
        self.client.force_login(self.user)
        self.client.cookies['PINGUINO'] = '0'
        response = self.client.get(self.url)
        assert str(
            amo.ACTIVE_SURVEYS[self.survey_id].callout_text
        ) in response.content.decode('utf-8')

        # Also shown on landing page
        self.url = reverse('devhub.index')
        response = self.client.get(self.url)
        assert str(
            amo.ACTIVE_SURVEYS[self.survey_id].callout_text
        ) in response.content.decode('utf-8')

    @override_flag('pinguino-switch', active=True)
    def test_pinguino_switch_back_survey_not_shown_if_response_exists(self):
        self.survey_id = amo.PINGUINO_SWITCH_BACK_SURVEY_ALCHEMER_ID
        self.client.force_login(self.user)
        self.client.cookies['PINGUINO'] = '0'

        # A response to the base developer experience survey doesn't matter.
        SurveyResponse.objects.create(
            user=self.user, survey_id=amo.DEV_EXP_SURVEY_ALCHEMER_ID
        )
        response = self.client.get(self.url)
        assert str(
            amo.ACTIVE_SURVEYS[self.survey_id].callout_text
        ) in response.content.decode('utf-8')

        # A response to the switch back survey does.
        SurveyResponse.objects.create(user=self.user, survey_id=self.survey_id)
        response = self.client.get(self.url)
        assert str(
            amo.ACTIVE_SURVEYS[self.survey_id].callout_text
        ) not in response.content.decode('utf-8')

    def test_pinguino_switch_back_survey_not_shown_if_flag_is_off(self):
        self.survey_id = amo.PINGUINO_SWITCH_BACK_SURVEY_ALCHEMER_ID
        self.client.force_login(self.user)
        # Cookie set to '0' would show the banner but the pinguino flag is off.
        self.client.cookies['PINGUINO'] = '0'
        response = self.client.get(self.url)
        assert str(
            amo.ACTIVE_SURVEYS[self.survey_id].callout_text
        ) not in response.content.decode('utf-8')


class TestRequestContentReview(TestCase):
    fixtures = ['base/users', 'base/addon_3615']

    def setUp(self):
        self.client.force_login(UserProfile.objects.get(email='del@icio.us'))
        self.addon = self.get_addon()
        self.request_content_review_url = self.addon.get_dev_url(
            'rejected_review_request'
        )

    def get_addon(self):
        return Addon.objects.get(id=3615)

    def _test_owner_can_request_listing_content_review(self):
        AddonApprovalsCounter.objects.update_or_create(
            addon=self.addon,
            defaults={
                'content_review_status': (
                    AddonApprovalsCounter.CONTENT_REVIEW_STATUSES.FAIL
                )
            },
        )
        self.addon.update(status=amo.STATUS_REJECTED)

        response = self.client.post(self.request_content_review_url)
        self.assert3xx(response, self.addon.get_dev_url(), 302)
        addon = self.get_addon()
        assert (
            addon.addonapprovalscounter.content_review_status
            == AddonApprovalsCounter.CONTENT_REVIEW_STATUSES.REQUESTED
        )
        assert addon.status == amo.STATUS_REJECTED  # no change

        entry = ActivityLog.objects.exclude(action=amo.LOG.LOG_IN.id).get()
        assert entry.action == amo.LOG.REJECTED_LISTING_REVIEW_REQUEST.id
        assert str(self.addon.name) in entry.to_string()

    @mock.patch('olympia.abuse.tasks.submit_addon_change_for_content_review.delay')
    @override_switch('content-review-in-cinder', active=False)
    def test_owner_can_request_listing_content_review_cinder_switch_off(
        self, task_mock
    ):
        self._test_owner_can_request_listing_content_review()
        task_mock.assert_not_called()

    @mock.patch('olympia.abuse.tasks.submit_addon_change_for_content_review.delay')
    @override_switch('content-review-in-cinder', active=True)
    def test_owner_can_request_listing_content_review_cinder_switch_on(self, task_mock):
        self._test_owner_can_request_listing_content_review()
        alog = ActivityLog.objects.get(
            action=amo.LOG.REJECTED_LISTING_REVIEW_REQUEST.id
        )
        assert task_mock.call_count == 1
        task_mock.assert_called_with(activity_log_pk=alog.pk)

    def test_non_owner_cannot_request_listing_content_review(self):
        self.addon.update(status=amo.STATUS_REJECTED)
        AddonApprovalsCounter.objects.update_or_create(
            addon=self.addon,
            defaults={
                'content_review_status': (
                    AddonApprovalsCounter.CONTENT_REVIEW_STATUSES.FAIL
                )
            },
        )
        self.client.logout()
        self.client.force_login(UserProfile.objects.get(email='regular@mozilla.com'))
        response = self.client.post(self.request_content_review_url)
        assert response.status_code == 403
        assert (
            self.addon.addonapprovalscounter.content_review_status
            == AddonApprovalsCounter.CONTENT_REVIEW_STATUSES.FAIL
        )

    def test_unpriviledged_user_cannot_request_listing_content_review(self):
        self.addon.update(status=amo.STATUS_REJECTED)
        AddonApprovalsCounter.objects.update_or_create(
            addon=self.addon,
            defaults={
                'content_review_status': (
                    AddonApprovalsCounter.CONTENT_REVIEW_STATUSES.FAIL
                )
            },
        )
        self.client.logout()
        response = self.client.post(self.request_content_review_url)
        assert response.status_code == 302
        assert (
            self.addon.addonapprovalscounter.content_review_status
            == AddonApprovalsCounter.CONTENT_REVIEW_STATUSES.FAIL
        )

    def test_user_cannot_request_review_of_non_rejected_listing(self):
        self.addon.update(status=amo.STATUS_APPROVED)
        AddonApprovalsCounter.objects.update_or_create(
            addon=self.addon,
            defaults={
                'content_review_status': (
                    AddonApprovalsCounter.CONTENT_REVIEW_STATUSES.PASS
                )
            },
        )

        response = self.client.post(self.request_content_review_url)
        assert response.status_code == 404
        assert (
            self.addon.addonapprovalscounter.content_review_status
            == AddonApprovalsCounter.CONTENT_REVIEW_STATUSES.PASS
        )


@override_switch('enable-devhub-support-form', active=True)
@override_settings(FXA_SUPPORT_SECRET='mysecret')
class TestSupportView(TestCase):
    def setUp(self):
        super().setUp()
        self.user = user_factory()
        self.url = reverse('devhub.support')

    @override_switch('enable-devhub-support-form', active=False)
    def test_switch_inactive_returns_404(self):
        self.client.force_login(self.user)
        assert self.client.get(self.url).status_code == 404
        assert self.client.post(self.url, {}).status_code == 404

    @override_settings(FXA_SUPPORT_SECRET='')
    def test_no_secret_returns_404(self):
        self.client.force_login(self.user)
        assert self.client.get(self.url).status_code == 404
        assert self.client.post(self.url, {}).status_code == 404

    def test_get_anonymous_redirects(self):
        response = self.client.get(self.url)
        assert response.status_code == 302
        assert 'authorization' in response['Location']

    def test_get_renders_form(self):
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        assert response.status_code == 200
        assert 'form' in response.context

    def test_get_renders_faq(self):
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        assert response.status_code == 200
        doc = pq(response.content)
        assert [s.attrib['id'] for s in doc('section.faq-section')] == [
            'reviews',
            'api-keys',
            'accounts',
            'appeals',
            'listings',
        ]
        items = doc('details.faq-item')
        assert items.length == 21
        # Collapsed by default: only the questions are visible.
        assert all(item.attrib.get('open') is None for item in items)
        for item in items.items():
            assert item.children('summary').length == 1
            assert item.children('.faq-answer').length == 1

    def test_faq_removed_questions(self):
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        doc = pq(response.content)
        assert doc('#cannot-sign-in').length == 0
        assert doc('#data-collection').length == 0
        assert doc('#restricted-appeal').length == 0
        assert doc('#stats').length == 0
        assert doc('#approved-404').length == 0
        assert '404' not in doc('.faq-section').text()

    def test_faq_api_key_email_mentions_apple_relay(self):
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        doc = pq(response.content)
        assert "Apple's Hide My Email relay" in doc('#api-key-email').text()

    def test_faq_no_email_points_to_suppressed_email_banner(self):
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        doc = pq(response.content)
        no_email = doc('#no-email')
        assert 'banner at the top of the page' in no_email.text()
        assert no_email.find('a[href="#contact"]').length == 0

    def test_faq_approved_not_visible_explains_unlisted_channel(self):
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        doc = pq(response.content)
        item = doc('#approved-not-visible')
        assert (
            item.children('summary')
            .text()
            .startswith('My version has been approved, but it is not visible')
        )
        answer = item.find('.faq-answer').text()
        assert 'On your own' in answer
        assert 'On this site' in answer

    def test_every_faq_item_has_permalink(self):
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        doc = pq(response.content)
        items = doc('details.faq-item')
        ids = [item.attrib['id'] for item in items]
        assert len(ids) == len(set(ids))
        for item in items.items():
            permalink = item.find('summary a.faq-permalink')
            assert permalink.length == 1
            assert permalink.attr('href') == f'#{item.attr("id")}'
            assert permalink.attr('aria-label') == 'Link to this question'

    def test_faq_contact_links_point_to_form_section(self):
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        doc = pq(response.content)
        contact_links = doc('.faq-answer a[href="#contact"]')
        assert contact_links.length == 2
        for link in contact_links.items():
            assert link.text() == 'contact form below'
        assert doc('section#contact').length == 1

    def test_faq_external_links_open_in_new_tab(self):
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        doc = pq(response.content)
        external = doc('.faq-answer a[href^="http"]')
        assert external.length > 0
        for link in external:
            assert link.attrib['target'] == '_blank'
            assert link.attrib['rel'] == 'noopener noreferrer'

    def test_form_comes_after_faq(self):
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        doc = pq(response.content)
        sections = [s.attrib['id'] for s in doc('section.primary > section')]
        assert sections[-1] == 'contact'
        assert doc('section#contact form#support-form').length == 1
        assert doc('.faq-section form').length == 0

    def test_nav_link(self):
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        doc = pq(response.content)
        assert doc(f'#site-nav a[href="{self.url}"]').text() == 'Support'

    def test_get_renders_unchecked_faq_confirmation(self):
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        doc = pq(response.content)
        checkbox = doc('#support-faq-confirm')
        assert checkbox.length == 1
        assert checkbox.attr('checked') is None
        assert doc('label[for="support-faq-confirm"]').text() == (
            'My question is not covered by the FAQ above, and I want to send a '
            'support request.'
        )
        # The form is revealed in CSS by a sibling selector, so the checkbox
        # has to come before the form under the same parent.
        assert checkbox.next_all('form#support-form').length == 1

    def test_post_invalid_keeps_faq_confirmation_checked(self):
        self.client.force_login(self.user)
        response = self.client.post(
            self.url, {'summary': '', 'category': '', 'body': ''}
        )
        assert response.status_code == 200
        doc = pq(response.content)
        assert doc('#support-faq-confirm').attr('checked') is not None

    def _post(self, data=None, follow=False):
        payload = {
            'summary': 'Something is broken',
            'category': 'technical',
            'body': 'Please help me fix this issue.',
        }
        if data:
            payload.update(data)
        return self.client.post(self.url, payload, follow=follow)

    def test_post_anonymous_redirects(self):
        response = self._post()
        assert response.status_code == 302

    def test_post_invalid_missing_fields(self):
        self.client.force_login(self.user)
        response = self.client.post(
            self.url, {'summary': '', 'category': '', 'body': ''}
        )
        assert response.status_code == 200
        form = response.context['form']
        assert form.errors

    def test_post_invalid_fields_too_long(self):
        self.client.force_login(self.user)
        response = self.client.post(
            self.url,
            {
                'summary': 'x' * 256,
                'category': 'technical',
                'body': 'x' * 10001,
            },
        )
        assert response.status_code == 200
        form = response.context['form']
        assert 'summary' in form.errors
        assert 'body' in form.errors

    @mock.patch('olympia.devhub.tasks.create_support_ticket.delay')
    def test_post_success(self, mock_task):
        self.client.force_login(self.user)
        with self.settings(FXA_SUPPORT_BRAND_ID=None):
            response = self._post(follow=True)
        assert response.status_code == 200
        mock_task.assert_called_once()
        (payload,) = mock_task.call_args[0]
        assert payload['topic'] == 'technical'
        assert payload['subject'] == 'Something is broken'
        assert payload['email'] == self.user.email
        assert 'brand_id' not in payload
        assert len(response.context['messages']) == 1
        msg = list(response.context['messages'])[0]
        assert msg.level_tag == 'success'

    @mock.patch('olympia.devhub.tasks.create_support_ticket.delay')
    def test_post_success_with_brand_id(self, mock_task):
        self.client.force_login(self.user)
        with self.settings(FXA_SUPPORT_BRAND_ID=12345):
            response = self._post(follow=True)
        assert response.status_code == 200
        (payload,) = mock_task.call_args[0]
        assert payload['brand_id'] == 12345

    def test_post_throttled_user(self):
        self.client.force_login(self.user)
        with time_machine.travel(datetime.now(), tick=False):
            for _x in range(10):
                self._add_fake_throttling_action(
                    view_class=SupportForm,
                    url=self.url,
                    user=self.user,
                    remote_addr='1.2.3.4',
                )
            response = self._post()
        assert response.status_code == 200
        form = response.context['form']
        assert form.non_field_errors() == [
            'You have submitted this form too many times recently. '
            'Please try again after some time.'
        ]

    def test_post_throttled_ip(self):
        with time_machine.travel(datetime.now(), tick=False):
            for _x in range(20):
                self._add_fake_throttling_action(
                    view_class=SupportForm,
                    url=self.url,
                    user=user_factory(),
                    remote_addr='5.6.7.8',
                )
            self.client.force_login(self.user)
            response = self.client.post(
                self.url,
                {
                    'summary': 'Something is broken',
                    'category': 'technical',
                    'body': 'Please help me fix this issue.',
                },
                REMOTE_ADDR='5.6.7.8',
                HTTP_X_FORWARDED_FOR=f'5.6.7.8, {get_random_ip()}',
            )
        assert response.status_code == 200
        form = response.context['form']
        assert form.non_field_errors() == [
            'You have submitted this form too many times recently. '
            'Please try again after some time.'
        ]


@override_switch('enable-devhub-support-form', active=True)
@override_settings(FXA_SUPPORT_SECRET='mysecret')
class TestSupportAPI(TestCase):
    client_class = APITestClientSessionID

    def setUp(self):
        super().setUp()
        self.user = user_factory()
        self.api_url = reverse_ns('developer-support')

        self.payload = {
            'summary': 'Something is broken',
            'category': 'technical',
            'body': 'Please help me fix this issue.',
        }

    def _post(self, data=None):
        if data is None:
            data = self.payload
        return self.client.post(
            self.api_url,
            data=json.dumps(data),
            content_type='application/json',
        )

    @override_switch('enable-devhub-support-form', active=False)
    def test_api_switch_inactive_returns_404(self):
        self.client.login_api(self.user)
        response = self._post()
        assert response.status_code == 404

    @override_settings(FXA_SUPPORT_SECRET='')
    def test_api_no_secret_returns_404(self):
        self.client.login_api(self.user)
        response = self._post()
        assert response.status_code == 404

    def test_api_post_anonymous_returns_401(self):
        response = self._post()
        assert response.status_code == 401

    def test_api_post_invalid_missing_fields(self):
        self.client.login_api(self.user)
        response = self._post({'summary': '', 'category': '', 'body': ''})
        assert response.status_code == 400
        data = response.json()
        assert 'may not be blank' in data['summary'][0]
        assert 'may not be blank' in data['body'][0]
        assert 'is not a valid choice' in data['category'][0]

    @mock.patch('olympia.devhub.tasks.create_support_ticket.delay')
    def test_api_post_success(self, mock_task):
        self.client.login_api(self.user)
        with self.settings(FXA_SUPPORT_BRAND_ID=None):
            response = self._post()
        assert response.status_code == 202
        mock_task.assert_called_once()
        (payload,) = mock_task.call_args[0]
        assert payload['topic'] == 'technical'
        assert payload['subject'] == 'Something is broken'
        assert payload['email'] == self.user.email
        assert 'brand_id' not in payload

    @mock.patch('olympia.devhub.tasks.create_support_ticket.delay')
    def test_api_post_success_with_brand_id(self, mock_task):
        self.client.login_api(self.user)
        with self.settings(FXA_SUPPORT_BRAND_ID=12345):
            response = self._post()
        assert response.status_code == 202
        (payload,) = mock_task.call_args[0]
        assert payload['brand_id'] == 12345

    def test_api_post_throttled_user(self):
        self.client.login_api(self.user)
        with time_machine.travel(datetime.now(), tick=False):
            for _x in range(10):
                self._add_fake_throttling_action(
                    view_class=SupportForm,
                    url=self.api_url,
                    user=self.user,
                    remote_addr='1.2.3.4',
                )
            response = self._post()
        assert response.status_code == 429

    def test_api_post_throttled_ip(self):
        with time_machine.travel(datetime.now(), tick=False):
            for _x in range(20):
                self._add_fake_throttling_action(
                    view_class=SupportForm,
                    url=self.api_url,
                    user=user_factory(),
                    remote_addr='5.6.7.8',
                )
            self.client.login_api(self.user)
            response = self.client.post(
                self.api_url,
                data=json.dumps(self.payload),
                content_type='application/json',
                REMOTE_ADDR='5.6.7.8',
                HTTP_X_FORWARDED_FOR=f'5.6.7.8, {get_random_ip()}',
            )
        assert response.status_code == 429


class TestDeveloperAgreementAPI(TestCase):
    client_class = APITestClientSessionID

    def setUp(self):
        super().setUp()
        self.api_url = reverse_ns('developer-agreement')
        self.change_date = datetime(2020, 1, 1, 0, 0)
        self.fallback = datetime.strftime(
            settings.DEV_AGREEMENT_CHANGE_FALLBACK, '%Y-%m-%d %H:%M'
        )
        set_config(
            'last_dev_agreement_change_date',
            self.change_date.strftime('%Y-%m-%d %H:%M'),
        )
        self.data = {'last_developer_agreement_change': self.change_date.isoformat()}

    def _post(self, **kwargs):
        return self.client.post(
            self.api_url,
            data=json.dumps(self.data),
            content_type='application/json',
            **kwargs,
        )

    def test_anon_returns_forbidden(self):
        response = self._post()
        assert response.status_code == 401

        response = self.client.get(self.api_url)
        assert response.status_code == 401

    @mock.patch('olympia.users.utils.RestrictionChecker.is_submission_allowed')
    def test_submission_not_allowed(self, is_submission_allowed_mock):
        is_submission_allowed_mock.return_value = False
        user = user_factory(read_dev_agreement=None)
        self.client.login_api(user)

        # Cannot accept if submission is not allowed.
        response = self._post()
        assert response.status_code == 400
        user.reload()
        assert not user.read_dev_agreement

        # ...but can still get
        response = self.client.get(self.api_url)
        assert response.status_code == 200

    @mock.patch('olympia.users.utils.RestrictionChecker.is_submission_allowed')
    def test_already_accepted_agreement(self, is_submission_allowed_mock):
        is_submission_allowed_mock.return_value = True
        user = user_factory(read_dev_agreement=self.days_ago(1))
        self.client.login_api(user)

        # Post returns 400 if already accepted the newest agreement.
        response = self._post()
        assert response.status_code == 400
        user.reload()
        self.assertCloseToNow(user.read_dev_agreement, now=self.days_ago(1))

        # ...but can still get
        response = self.client.get(self.api_url)
        assert response.status_code == 200

    @mock.patch('olympia.users.utils.RestrictionChecker.is_submission_allowed')
    def test_basic(self, is_submission_allowed_mock):
        is_submission_allowed_mock.return_value = True
        user = user_factory(display_name=None, read_dev_agreement=None)
        self.client.login_api(user)

        # First get.
        response = self.client.get(self.api_url)
        assert response.status_code == 200
        assert response.json() == {
            'display_name': None,
            'has_read_developer_agreement': False,
            'last_developer_agreement_change': self.change_date.isoformat(),
        }

        # Rejects with no display name.
        response = self._post()
        assert response.status_code == 400

        # Can accept with display name.
        self.data['display_name'] = 'myuser'
        response = self._post()
        assert response.status_code == 202

        # Reflected in get
        response = self.client.get(self.api_url)
        assert response.status_code == 200
        assert response.json() == {
            'display_name': 'myuser',
            'has_read_developer_agreement': True,
            'last_developer_agreement_change': self.change_date.isoformat(),
        }

        # If the dev agreement is updated, get reflects this
        # (i.e user has not accepted newest agreement).
        with time_machine.travel(datetime.now() + timedelta(5), tick=False):
            update_day = datetime.now().replace(second=0, microsecond=0)
            set_config(
                'last_dev_agreement_change_date', update_day.strftime('%Y-%m-%d %H:%M')
            )
            response = self.client.get(self.api_url)
            assert response.status_code == 200
            assert response.json() == {
                'display_name': 'myuser',
                'has_read_developer_agreement': False,
                'last_developer_agreement_change': update_day.isoformat(),
            }

            # Cannot accept with display name, since it exists
            response = self._post()
            assert response.status_code == 400

            # Can accept.
            self.data.pop('display_name')
            self.data['last_developer_agreement_change'] = update_day.isoformat()
            response = self._post()
            assert response.status_code == 202

            response = self.client.get(self.api_url)
            assert response.status_code == 200
            assert response.json() == {
                'display_name': 'myuser',
                'has_read_developer_agreement': True,
                'last_developer_agreement_change': update_day.isoformat(),
            }

    def test_throttled_user(self):
        user = user_factory(read_dev_agreement=None)
        self.client.login_api(user)
        with time_machine.travel(datetime.now(), tick=False):
            for _x in range(8):
                self._add_fake_throttling_action(
                    view_class=DeveloperAgreementView,
                    url=self.api_url,
                    user=user,
                    remote_addr='1.2.3.4',
                )
            response = self._post()
        assert response.status_code == 429
        assert user.has_anonymous_display_name

    def test_throttle_skips_get(self):
        user = user_factory(read_dev_agreement=None)
        self.client.login_api(user)
        with time_machine.travel(datetime.now(), tick=False):
            for _x in range(8):
                self._add_fake_throttling_action(
                    view_class=DeveloperAgreementView,
                    url=self.api_url,
                    user=user,
                    remote_addr='1.2.3.4',
                )
            response = self.client.get(self.api_url)
        assert response.status_code == 200

    def test_throttled_ip(self):
        with time_machine.travel(datetime.now(), tick=False):
            for _x in range(16):
                self._add_fake_throttling_action(
                    view_class=DeveloperAgreementView,
                    url=self.api_url,
                    user=user_factory(),
                    remote_addr='5.6.7.8',
                )
            user = user_factory(read_dev_agreement=None)
            self.client.login_api(user)
            response = self._post(
                REMOTE_ADDR='5.6.7.8',
                HTTP_X_FORWARDED_FOR=f'5.6.7.8, {get_random_ip()}',
            )
        assert response.status_code == 429
        assert user.has_anonymous_display_name


@override_flag('pinguino-switch', active=True)
class TestSwitchPinguino(TestCase):
    def setUp(self):
        super().setUp()
        # For the moment pinguino requires auth and 2FA.
        self.client.force_login_with_2fa(user_factory())
        self.url = reverse('devhub.switch-pinguino')

    def test_auth_missing(self):
        self.client.logout()
        response = self.client.get(self.url)
        assert response.status_code == 302
        assert response['location'] != reverse('devhub.index')
        expected_location = fxa_login_url(
            config=settings.FXA_CONFIG['default'],
            state=self.client.session['fxa_state'],
            next_path=self.url,
            enforce_2fa=True,
            login_hint=None,
        )
        assert response['location'] == expected_location

    def test_2fa_missing(self):
        user = user_factory()
        self.client.force_login(user)
        response = self.client.get(self.url)
        assert response.status_code == 302
        expected_location = fxa_login_url(
            config=settings.FXA_CONFIG['default'],
            state=self.client.session['fxa_state'],
            next_path=self.url,
            enforce_2fa=True,
            login_hint=user.email,
        )
        assert response['location'] == expected_location

    def test_enables_when_no_cookie(self):
        response = self.client.get(self.url)
        assert response.status_code == 302
        assert response['Location'] == reverse('devhub.index')
        assert response.cookies['PINGUINO'].value == '1'

    def test_enables_when_disabled(self):
        self.client.cookies['PINGUINO'] = '0'
        response = self.client.get(self.url)
        assert response.status_code == 302
        assert response['Location'] == reverse('devhub.index')
        assert response.cookies['PINGUINO'].value == '1'

    def test_disables_when_enabled(self):
        self.client.cookies['PINGUINO'] = '1'
        response = self.client.get(self.url)
        assert response.status_code == 302
        assert response['Location'] == reverse('devhub.index')
        assert response.cookies['PINGUINO'].value == '0'

    def test_redirects_to_path_param(self):
        response = self.client.get(self.url, {'path': '/en-US/developers/addon/x'})
        assert response.status_code == 302
        assert response['Location'] == '/en-US/developers/addon/x'
        assert response.cookies['PINGUINO'].value == '1'

    @override_flag('pinguino-switch', active=False)
    def test_cannot_enable_when_flag_inactive(self):
        # With the flag off, hitting the url can only turn pinguino off, never on.
        response = self.client.get(self.url)
        assert response.status_code == 302
        assert response['Location'] == reverse('devhub.index')
        assert response.cookies['PINGUINO'].value == '0'


@override_settings(
    PINGUINO_DEV_SERVER_URL='http://pinguino:5273',
    STATIC_URL_PREFIX='/static-server/',
)
@override_settings(
    PINGUINO_DEV_SERVER_URL='http://pinguino:5273',
    STATIC_URL_PREFIX='/static-server/',
)
class TestServePinguino(TestCase):
    # The URL the dev server serves the SPA shell from: the vite base is
    # STATIC_URL_PREFIX + 'pinguino/'.
    dev_server_url = 'http://pinguino:5273/static-server/pinguino/'
    # The shell as shipped: the token placeholder is filled in per-request.
    shell = (
        b'<html><body>'
        b'<pinguino-app token="INSERT_TOKEN_HERE"></pinguino-app>'
        b'</body></html>'
    )

    def _request(self, path='/developers/', *, has_two_factor_authentication=True):
        # The view reads request.session.session_key; a bare RequestFactory
        # request has no session (middleware adds it), so supply one.
        request = RequestFactory().get(path)
        request.user = user_factory()
        self.initialize_session(
            {
                'has_two_factor_authentication': has_two_factor_authentication,
                'fxa_auth_at': int(datetime.now().timestamp()),
            },
            request=request,
        )
        return request

    @override_settings(DEV_MODE=True)
    @responses.activate
    def test_dev_mode_proxies_vite_dev_server(self):
        responses.add(
            responses.GET,
            self.dev_server_url,
            body=self.shell,
            content_type='text/html',
            status=200,
        )
        response = serve_pinguino(self._request('/developers/addon/5'))
        assert response.status_code == 200
        assert response['Content-Type'] == 'text/html'
        assert b'<pinguino-app' in response.content
        # We fetch the shell once, from the dev server's base, regardless of the
        # requested path (the SPA router handles the path client-side).
        assert len(responses.calls) == 1
        assert responses.calls[0].request.url == self.dev_server_url

        responses.add(
            responses.GET,
            self.dev_server_url,
            body=self.shell,
            content_type='text/html',
            status=404,
        )
        response = serve_pinguino(self._request('/developers/addon/5'))
        assert response.status_code == 404

    @override_settings(DEV_MODE=True)
    @responses.activate
    def test_dev_mode_propagates_upstream_status(self):
        responses.add(responses.GET, self.dev_server_url, body='boom', status=502)
        response = serve_pinguino(self._request('/developers/'))
        assert response.status_code == 502

    @override_settings(DEV_MODE=False, STATIC_ROOT='/fake/static/root')
    def test_production_serves_built_shell_from_static_root(self):
        opener = mock.mock_open(read_data=self.shell)
        with mock.patch('olympia.devhub.views.open', opener, create=True):
            response = serve_pinguino(self._request('/developers/addon/5'))
        opener.assert_called_once_with('/fake/static/root/pinguino/index.html', 'rb')
        assert response.status_code == 200
        assert response['Content-Type'] == 'text/html'
        assert b'<pinguino-app' in response.content

    @override_settings(DEV_MODE=True)
    @responses.activate
    def test_injects_session_token_into_shell(self):
        responses.add(
            responses.GET,
            self.dev_server_url,
            body=self.shell,
            content_type='text/html',
            status=200,
        )
        request = self._request()
        response = serve_pinguino(request)
        assert request.session.session_key
        assert (
            f'<pinguino-app token="{request.session.session_key}"></pinguino-app>'
            in str(response.content)
        )
        assert b'INSERT_TOKEN_HERE' not in response.content

    @override_settings(DEV_MODE=True)
    @responses.activate
    def test_2fa_required(self):
        responses.add(
            responses.GET,
            self.dev_server_url,
            body=self.shell,
            content_type='text/html',
            status=200,
        )
        request = self._request(has_two_factor_authentication=False)
        response = serve_pinguino(request)
        assert response.status_code == 302
        expected_url = fxa_login_url(
            config=settings.FXA_CONFIG['default'],
            state=request.session['fxa_state'],
            next_path=request.path,
            enforce_2fa=True,
            login_hint=request.user.email,
        )
        self.assert3xx(response, expected_url)


@override_flag('pinguino-switch', active=True)
@override_settings(
    DEV_MODE=True,
    PINGUINO_DEV_SERVER_URL='http://pinguino:5273',
    STATIC_URL_PREFIX='/static-server/',
)
class TestPinguinoRouting(TestCase):
    dev_server_url = 'http://pinguino:5273/static-server/pinguino/'

    @responses.activate
    def test_developers_routed_to_pinguino_with_cookie(self):
        responses.add(
            responses.GET,
            self.dev_server_url,
            body='<pinguino-app></pinguino-app>',
            content_type='text/html',
        )
        self.client.force_login_with_2fa(user_factory())
        self.client.cookies['PINGUINO'] = '1'
        response = self.client.get('/en-US/developers/addon/5')
        assert response.status_code == 200
        assert response.resolver_match.func == serve_pinguino
        assert b'<pinguino-app>' in response.content

        expected_frame_csp = ' '.join(
            list(settings.CONTENT_SECURITY_POLICY['DIRECTIVES']['frame-src'])
            + ['https://survey.alchemer.com/s3/8957813/New-DevHub-Feedback']
        )
        assert f'frame-src {expected_frame_csp}' in response['content-security-policy']

    def test_developers_routed_to_classic_devhub_without_cookie(self):
        self.client.force_login_with_2fa(user_factory())
        response = self.client.get('/en-US/developers/')
        # No urlconf switch happened, so the classic devhub handles it - not the
        # Pinguino shell view.
        assert response.resolver_match.func != serve_pinguino

        expected_frame_csp = ' '.join(
            settings.CONTENT_SECURITY_POLICY['DIRECTIVES']['frame-src']
        )
        assert f'frame-src {expected_frame_csp}' in response['content-security-policy']
        assert 'https://survey.alchemer.com/' not in response['content-security-policy']
