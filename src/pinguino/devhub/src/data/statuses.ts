import type { Addon, AddonKind, AddonType, CompatibleApp } from './types';

// AMO serializes `addon.status` and `version.file.status` through one map
// (amo.STATUS_CHOICES_API), so the strings share a namespace although each
// field only uses the subset documented in docs/topics/api/addons.rst.

// Mirrors acorn's StatusBadgeType, kept local so data/ needn't depend on the
// component library.
type BadgeType = 'default' | 'ghost' | 'success' | 'warning' | 'critical';

export interface StatusInfo {
  label: string;
  badge: BadgeType;
}

export type ApiStatus =
  | 'incomplete'
  | 'unreviewed'
  | 'nominated'
  | 'public'
  | 'disabled'
  | 'deleted'
  | 'rejected';

// `unreviewed` is the file-only spelling of `nominated`.
export type AddonStatus = Exclude<ApiStatus, 'unreviewed'>;
export type VersionStatus = Extract<
  ApiStatus,
  'unreviewed' | 'public' | 'disabled'
>;

// Labels are content-reviewed; see "DHUB - DevHub Redesign - Content Design
// Documentation". "Live" rather than "Approved" because approval is a version
// status with a different meaning — a version can be approved while the add-on
// isn't public — and "Deactivated by X" rather than "Disabled" because Firefox
// already uses "disabled" for an extension a user switched off.
export const ADDON_STATUS: Record<AddonStatus, StatusInfo> = {
  public: { label: 'Live', badge: 'success' },
  nominated: { label: 'Awaiting review', badge: 'warning' },
  incomplete: { label: 'Incomplete', badge: 'warning' },
  rejected: { label: 'Listing rejected', badge: 'critical' },
  disabled: { label: 'Deactivated by Mozilla', badge: 'critical' },
  deleted: { label: 'Deleted', badge: 'critical' },
};

export const VERSION_STATUS: Record<VersionStatus, StatusInfo> = {
  public: { label: 'Approved', badge: 'success' },
  unreviewed: { label: 'Awaiting review', badge: 'warning' },
  // Collapses rejected, Mozilla-disabled and author-disabled.
  disabled: { label: 'Deactivated by Mozilla', badge: 'critical' },
};

const UNKNOWN: StatusInfo = { label: 'Unknown', badge: 'default' };

// Review state only; author-hiding reports through VISIBILITY.
export function resolveAddonStatus(status: string | undefined): StatusInfo {
  return ADDON_STATUS[status as AddonStatus] ?? UNKNOWN;
}

// `reviewed` tells a rejection from a file no human reached; both are `disabled`.
export function resolveVersionStatus(
  status: string | undefined,
  {
    isDisabled = false,
    reviewed,
  }: { isDisabled?: boolean; reviewed?: string | null } = {},
): StatusInfo {
  const info = VERSION_STATUS[status as VersionStatus];
  if (!info) return UNKNOWN;
  if (status !== 'disabled') return info;
  if (isDisabled) {
    return { label: 'Deactivated by developer', badge: 'warning' };
  }
  // If we've reached this point, the version is in disabled status, so it
  // either has been Rejected following a review, or automatically Deactivated
  // by Mozilla.
  return reviewed
    ? { label: 'Rejected', badge: 'critical' }
    : VERSION_STATUS.disabled;
}

export type AddonVisibility = 'visible' | 'invisible';

// The add-on status for a developer-deactivated listing. The content doc also
// proposes splitting this into Visible / Paused / Hidden, but `is_disabled` is
// a boolean, so there's no third state to resolve until the API grows one.
export const VISIBILITY: Record<AddonVisibility, StatusInfo> = {
  visible: { label: 'Visible', badge: 'success' },
  invisible: { label: 'Deactivated by developer', badge: 'ghost' },
};

// `is_disabled` writes to the author's own setting but reads back true for
// Mozilla-disabled add-ons too, so this can't tell the two apart.
export function resolveVisibility(isDisabled: boolean): AddonVisibility {
  return isDisabled ? 'invisible' : 'visible';
}

// The single state to show for a listing. Author-set invisibility outranks the
// review status: it's the thing they chose, and the thing they undo.
export function resolveListingState(
  status: StatusInfo,
  visibility: AddonVisibility,
): StatusInfo {
  return status !== ADDON_STATUS.disabled && visibility === 'invisible'
    ? VISIBILITY.invisible
    : status;
}

// An author can't un-hide what Mozilla disabled or deleted.
// (devhub/includes/listing_visibility.html)
export function canChangeVisibility(status: string | undefined): boolean {
  return status !== 'disabled' && status !== 'deleted';
}

export function canSubmitListed(addon: Addon): boolean {
  const { status } = addon;
  if (
    addon.visibility === 'invisible' ||
    status === ADDON_STATUS.disabled ||
    status === ADDON_STATUS.deleted ||
    status === ADDON_STATUS.rejected
  ) {
    return false;
  }
  return !hasIncompleteListing(addon);
}

export function hasIncompleteListing(addon: Addon): boolean {
  return (
    addon.status === ADDON_STATUS.incomplete &&
    !!addon.channels?.includes('listed') &&
    !(addon.name && addon.summary && addon.categories?.length)
  );
}

export const APP_NAMES: Record<CompatibleApp, string> = {
  firefox: 'Firefox',
  android: 'Firefox for Android',
};

export const COMPATIBLE_APPS = Object.keys(APP_NAMES) as CompatibleApp[];

// Version compatibility is keyed by whatever apps the API returns.
export function isCompatibleApp(app: string): app is CompatibleApp {
  return Object.hasOwn(APP_NAMES, app);
}

// The apps a type's compatibility can name, as the API allows: dictionaries
// can't set it (amo.NO_COMPAT_CHANGES), devhub never offers it for static
// themes, and a language pack's manifest only ever yields Firefox.
export function compatibleApps(type: AddonType): CompatibleApp[] {
  if (type === 'extension') return COMPATIBLE_APPS;
  return type === 'language' ? ['firefox'] : [];
}

export function addonKind(type: AddonType): AddonKind {
  return type === 'statictheme' ? 'theme' : 'extension';
}
