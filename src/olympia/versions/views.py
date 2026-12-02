import mimetypes
import os
import posixpath
import six
from urllib.parse import unquote

from django import http
from django.conf import settings
from django.db.transaction import non_atomic_requests
from django.shortcuts import get_object_or_404, redirect
from django.utils._os import safe_join
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_safe
from django.views.static import serve as serve_static

import olympia.core.logger

from olympia import amo
from olympia.access import acl
from olympia.addons.decorators import (
    addon_view_factory, owner_or_unlisted_reviewer)
from olympia.addons.models import Addon, Persona
from olympia.amo.templatetags.jinja_helpers import user_media_path
from olympia.amo.urlresolvers import reverse
from olympia.amo.utils import (
    HttpResponseSendFile, caddy_file_response, render, urlparams)
from olympia.files.models import File
from olympia.versions.models import Version


# The version detail page redirects to the version within pagination, so we
# need to enforce the number of versions per page.
PER_PAGE = 30
addon_view = addon_view_factory(Addon.objects.valid)


def serve_image(request, path, document_root):
    if settings.CADDY_FILE_ROOT:
        # Resolve the same relative image path and MIME type as Django's serve().
        relative = posixpath.normpath(unquote(path)).lstrip('/')
        fullpath = safe_join(document_root, relative)
        content_type, encoding = mimetypes.guess_type(fullpath)
        response = caddy_file_response(
            request, fullpath, content_type or 'application/octet-stream',
            directory=document_root)
        if response is not None:
            if encoding:
                response['Content-Encoding'] = encoding
            return response
    return serve_static(request, path, document_root=document_root)


serve_public_image = cache_control(
    public=True, max_age=settings.PUBLIC_ASSET_MAX_AGE)(serve_image)
serve_private_image = cache_control(private=True, no_store=True)(serve_image)

log = olympia.core.logger.getLogger('z.versions')


def _version_list_qs(addon):
    # We only show versions that have files with the right status.
    if addon.is_unreviewed():
        status = amo.STATUS_AWAITING_REVIEW
    else:
        status = amo.STATUS_PUBLIC
    return (addon.versions.filter(channel=amo.RELEASE_CHANNEL_LISTED)
                          .filter(files__status=status)
                          .distinct().order_by('-created'))


@addon_view
@non_atomic_requests
def version_list(request, addon):
    qs = _version_list_qs(addon)
    versions = amo.utils.paginate(request, qs, PER_PAGE)
    versions.object_list = list(versions.object_list)
    Version.transformer(versions.object_list)
    return render(request, 'versions/version_list.html', {
        'addon': addon, 'versions': versions})


@addon_view
@non_atomic_requests
def update_info(request, addon, version_num):
    version = Version.objects.filter(addon=addon, version=version_num,
                                     files__status__in=amo.VALID_FILE_STATUSES,
                                     channel=amo.RELEASE_CHANNEL_LISTED).last()
    if not version:
        raise http.Http404()
    return render(request, 'versions/update_info.html',
                  {'version': version},
                  content_type='application/xhtml+xml')


@non_atomic_requests
def update_info_redirect(request, version_id):
    version = get_object_or_404(Version.objects, pk=version_id)
    return redirect(reverse('addons.versions.update_info',
                            args=(version.addon.id, version.version)),
                    permanent=True)


# Should accept junk at the end for filename goodness.
@non_atomic_requests
def download_file(request, file_id, type=None, file_=None, addon=None,
                  direct=False):
    def is_appropriate_reviewer(addon, channel):
        return (acl.is_reviewer(request, addon)
                if channel == amo.RELEASE_CHANNEL_LISTED
                else acl.check_unlisted_addons_reviewer(request))

    if not file_:
        file_ = get_object_or_404(File.objects, pk=file_id)
    if not addon:
        addon = get_object_or_404(Addon.objects,
                                  pk=file_.version.addon_id)
    channel = file_.version.channel

    if addon.is_disabled or file_.status == amo.STATUS_DISABLED:
        if direct:
            raise http.Http404()
        if (is_appropriate_reviewer(addon, channel) or
                acl.check_addon_ownership(
                    request, addon, dev=True, ignore_disabled=True)):
            return HttpResponseSendFile(
                request, file_.guarded_file_path,
                content_type='application/x-xpinstall')
        else:
            log.info(
                u'download file {file_id}: addon/file disabled and '
                u'user {user_id} is not an owner or reviewer.'.format(
                    file_id=file_id, user_id=request.user.pk))
            raise http.Http404()  # Not owner or admin.

    if channel == amo.RELEASE_CHANNEL_UNLISTED:
        if direct:
            raise http.Http404()
        if (acl.check_unlisted_addons_reviewer(request) or
                acl.check_addon_ownership(
                    request, addon, dev=True, ignore_disabled=True)):
            return HttpResponseSendFile(
                request, file_.file_path,
                content_type='application/x-xpinstall')
        else:
            log.info(
                u'download file {file_id}: version is unlisted and '
                u'user {user_id} is not an owner or reviewer.'.format(
                    file_id=file_id, user_id=request.user.pk))
            raise http.Http404()  # Not owner or admin.

    attachment = bool(type == 'attachment')

    # Only the staff download view supplies a soft-deleted add-on. Its bytes
    # are still on disk but it has no public URL to redirect to.
    if direct or addon.is_deleted:
        response = HttpResponseSendFile(request, file_.file_path,
                                        content_type='application/x-xpinstall')
        if direct:
            # Recheck visibility before reusing a previously public package.
            response['Cache-Control'] = 'no-cache'
        if attachment:
            response['Content-Disposition'] = 'attachment'
        return response

    loc = urlparams(file_.get_file_cdn_url(attachment=attachment),
                    filehash=file_.hash)
    response = http.HttpResponseRedirect(loc)
    response['X-Target-Digest'] = file_.hash
    return response


@require_safe
@non_atomic_requests
def addon_media(request, addon_id, filename, attachment=None):
    """Final URL emitted by the download view and Thunderbird VersionCheck."""
    addon = get_object_or_404(Addon.objects, pk=addon_id)
    if addon.is_persona():
        if attachment:
            raise http.Http404()
        if addon.is_public():
            image_view = serve_public_image
        elif (acl.check_addon_ownership(
                request, addon, dev=True, ignore_disabled=True) or
                acl.check_personas_reviewer(request)):
            image_view = serve_private_image
        else:
            raise http.Http404()
        persona = get_object_or_404(Persona, addon=addon)
        names = (persona.header, persona.footer,
                 os.path.basename(persona.thumb_path),
                 os.path.basename(persona.preview_path),
                 os.path.basename(persona.icon_path))
        if filename not in names:
            raise http.Http404()
        return image_view(request, filename, document_root=os.path.join(
            user_media_path('addons'), str(addon.pk)))

    file_ = (File.objects.filter(filename=filename, version__addon=addon,
                                 version__deleted=False)
                         .order_by('-pk').first())
    if not file_:
        raise http.Http404()
    return download_file(request, file_.pk, file_=file_, addon=addon,
                         type='attachment' if attachment else None, direct=True)


@require_safe
@non_atomic_requests
def public_image(request, folder, path):
    return serve_public_image(request, path, document_root=user_media_path(folder))


def guard():
    return Addon.objects.filter(_current_version__isnull=False)


@addon_view_factory(guard)
@non_atomic_requests
def download_latest(request, addon, type='xpi', platform=None):
    platforms = [amo.PLATFORM_ALL.id]
    if platform is not None and int(platform) in amo.PLATFORMS:
        platforms.append(int(platform))
    version = addon._current_version_id
    files = File.objects.filter(platform__in=platforms,
                                version=version)
    try:
        # If there's a file matching our platform, it'll float to the end.
        file_ = sorted(files, key=lambda f: f.platform == platforms[-1])[-1]
    except IndexError:
        raise http.Http404()
    return download_file(request, file_.id, type=type, file_=file_,
                         addon=addon)


@non_atomic_requests
def download_source(request, version_id):
    version = get_object_or_404(Version.objects, pk=version_id)

    # General case: version is listed.
    if version.channel == amo.RELEASE_CHANNEL_LISTED:
        if not (version.source and
                (acl.check_addon_ownership(
                    request, version.addon, dev=True, ignore_disabled=True))):
            raise http.Http404()
    else:
        if not owner_or_unlisted_reviewer(request, version.addon):
            raise http.Http404  # Not listed, not owner or unlisted reviewer.
    res = HttpResponseSendFile(request, version.source.path)
    path = version.source.path
    if not isinstance(path, six.text_type):
        path = path.decode('utf8')
    name = os.path.basename(path.replace(u'"', u''))
    disposition = u'attachment; filename="{0}"'.format(name).encode('utf8')
    res['Content-Disposition'] = disposition
    return res
