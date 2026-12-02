from rest_framework.permissions import BasePermission

from olympia.users.utils import RestrictionChecker


class IsSubmissionAllowedFor(BasePermission):
    """
    Like is_submission_allowed_for_request, but in Permission form for use in
    the API. If the client is disallowed, a message property specifiying the
    reason is set on the permission instance to be returned to the client in
    the 403 response.
    """

    restriction_classes = None

    def has_permission(self, request, view):
        checker = RestrictionChecker(request=request)
        if not checker.is_submission_allowed(
            restriction_classes=self.restriction_classes
        ):
            self.message = checker.get_error_message()
            self.code = 'permission_denied_restriction'
            return False
        return True

    def has_object_permission(self, request, view, obj):
        return self.has_permission(request, view)


class HasReadDeveloperAgreement(IsSubmissionAllowedFor):
    @property
    def restriction_classes(self):
        from olympia.users.models import DeveloperAgreementRestriction

        return (DeveloperAgreementRestriction,)
