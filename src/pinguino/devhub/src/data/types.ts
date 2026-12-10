import type { AddonVisibility, StatusInfo } from './statuses';

// v5 always serializes translated fields as a { lang: value } object.
export type Localized = Record<string, string | null>;

export interface SiteStatus {
  readOnly: boolean;
  siteNotice: string | null;
  submissionNotice: string | null;
}

export interface Developer {
  id: string;
  name: string;
  email?: string;
  pictureUrl?: string;
  siteStatus: SiteStatus;
}

export type AddonKind = 'extension' | 'theme';
// The API's add-on types. AddonKind groups them the way devhub lists and
// submits them: dictionaries and language packs count as extensions.
export type AddonType = 'extension' | 'statictheme' | 'dictionary' | 'language';
export type AddonDistribution = 'listed' | 'unlisted' | 'enterprise';
export type FileStatus = 'public' | 'disabled' | 'unreviewed';

// The API's writable role values.
export type AddonAuthorRole = 'owner' | 'developer';

export interface AddonAuthor {
  name: string;
  // The add-on list API only carries the name; the authors endpoint adds the
  // rest, so these are optional.
  userId?: number;
  email?: string;
  role?: AddonAuthorRole;
  listed?: boolean;
}

// Fields for adding an author (via the pending-authors endpoint).
export interface AddonAuthorAdd {
  userId: number;
  role: AddonAuthorRole;
  listed: boolean;
}

export interface AddonScreenshot {
  id?: number;
  src: string;
  caption?: string;
}

// The promoted groups AMO badges on the listing; the others aren't shown to users.
export type PromotedCategory = 'line' | 'recommended';

export interface Addon {
  slug: string;
  name: string;
  type: AddonType;
  icon: string;
  status: StatusInfo;
  // Display string ("Sep 2 2025"); the API mapper formats ISO dates to this.
  lastUpdated: string;
  visibility: AddonVisibility;
  // Whether the author may still hide/unhide it; false once Mozilla has
  // disabled or deleted it, which `visibility` alone can't distinguish.
  canChangeVisibility: boolean;
  channels?: AddonDistribution[];
  promoted?: PromotedCategory[];
  // Extension logo (icon_url) and theme preview (previews[].image_url) from the
  // API; the card falls back to an icon / gradient bar when either is absent.
  iconUrl?: string;
  previewUrl?: string;
  // Fallback theme swatch when there's no preview image.
  gradient?: string;

  // Listing-detail fields for the manage page. All optional: the list API
  // doesn't return them yet, so they're mock-only and the page renders what's
  // present, falling back where absent.
  rating?: number;
  reviewCount?: number;
  averageDailyUsers?: number;
  homepageUrl?: string;
  listingUrl?: string;
  supportEmail?: string;
  supportUrl?: string;
  summary?: string;
  description?: string;
  categories?: string[];
  screenshots?: AddonScreenshot[];
  license?: string;
  developerComments?: string;
  privacyPolicyUrl?: string;
  uuid?: string;
  whiteboard?: string;
  // "Title" flags from the listing form (experimental, paid, EULA, privacy).
  flags?: {
    experimental?: boolean;
    requiresPayment?: boolean;
    hasEula?: boolean;
    hasPrivacyPolicy?: boolean;
  };
  currentVersion?: Version;
  latestListedVersion?: Version;
  latestUnlistedVersion?: Version;
  latestEnterpriseVersion?: Version;
  // Add-on specific, per-channel submission warning.
  submissionNotice?: Partial<Record<AddonDistribution, string | null>>;
}

// `count` is the author's total for that type, which outruns `results` once
// they own more than a page of them.
export interface AddonPage {
  results: Addon[];
  count: number;
}

export interface Version {
  id: number;
  version: string;
  channel: AddonDistribution;
  file: {
    id: number;
    url: string;
    size: number;
    status: FileStatus;
    created?: string;
  };
  release_notes?: Localized;
  is_source_editable?: boolean;
  approval_notes: string;
  source: string | null;
  edit_url: string;
  is_disabled: boolean;
  compatibility?: Record<string, { min: string; max: string }>;
  license?: VersionLicense | null;
  reviewed?: string | null;
}

export interface VersionLicense {
  slug: string | null;
  is_custom: boolean;
  name?: Localized;
  text?: Localized;
}

export interface VersionEdit {
  release_notes?: string;
  approval_notes?: string;
  compatibility?: Record<string, { min?: string; max?: string }>;
  is_disabled?: boolean;
}

// The subset of listing fields editable from the manage page's Listing Details
// card. Keyed by the API's writable field names so the edit form, its field
// errors, and the PATCH body all line up without renaming; patchAddon only
// localizes the translated fields. Seeding from the camelCase Addon read model
// is the one place names are translated (in the card).
export interface AddonListingEdit {
  name?: string;
  slug?: string;
  summary?: string;
  description?: string;
  homepage?: string;
  support_email?: string;
  support_url?: string;
  categories?: string[];
  is_experimental?: boolean;
  requires_payment?: boolean;
  developer_comments?: string;
  // Writes the author's own hide setting (the API maps it to
  // `disabled_by_user`), though it reads back true for Mozilla-disabled too.
  is_disabled?: boolean;
}

export interface AddonCreate extends AddonListingEdit {
  version: {
    upload: string;
    license?: string;
    custom_license?: { name: string; text: string };
    compatibility?: CompatibleApp[];
  };
}

export type VersionLicenseEdit = Pick<
  AddonCreate['version'],
  'license' | 'custom_license'
>;

export type VersionCreate = Omit<AddonCreate['version'], 'upload'>;

// A listing category (from /addons/categories/).
export interface Category {
  slug: string;
  name: string;
  type: AddonType;
}

// EULA and privacy-policy text live on a separate endpoint from the rest of the
// listing, so they have their own read/edit shapes.
export interface EulaPolicy {
  eula: string;
  privacyPolicy: string;
}

// A null value clears that policy; a string sets it.
export interface EulaPolicyEdit {
  eula?: string | null;
  privacyPolicy?: string | null;
}

export type VersionUpdate = Pick<
  Version,
  'version' | 'channel' | 'file' | 'reviewed' | 'is_disabled'
>;

export interface Update {
  id: string;
  title: string;
  message: string;
  // Null when the entry touches no version (e.g. an add-on-level event).
  version: VersionUpdate | null;
  date: string;
  // Absent when the action had no acting user. Reviewer actions arrive already
  // anonymised by the API, so this is safe to show to the developer as-is.
  user?: string;
  addonName: string;
  addonSlug: string;
}

// `total` counts every page, not this one — a short page isn't the last.
export interface ActivityPage {
  items: Update[];
  total: number;
}

export interface VersionPage {
  items: Version[];
  total: number;
}

export interface AgreementState {
  display_name: string | null;
  has_read_developer_agreement?: boolean;
  last_developer_agreement_change: string;
}

export interface AgreementAcceptState {
  last_developer_agreement_change: string;
  display_name?: string;
}

export interface ManifestData {
  name: string | Record<string, string> | null;
  summary: string | Record<string, string> | null;
  homepage: string | Record<string, string> | null;
  type: AddonType | null;
  explicitly_compatible_with_android: boolean;
}

export type CompatibleApp = 'firefox' | 'android';

export interface FileUpload {
  uuid: string;
  channel: AddonDistribution;
  manifest_data: ManifestData | null;
  processed: boolean;
  submitted: boolean;
  url: string;
  valid: boolean;
  validation: ValidationResult | null;
  version: string | null;
}

export interface ValidationMessage {
  type: 'error' | 'warning' | 'notice';
  message: string;
  description?: string;
  file?: string | null;
  line?: number | null;
  id?: string[];
  // On a duplicate add-on ID, the user's own add-on that already has it.
  addon?: { id: number; slug: string; name: string };
}

export interface ValidationResult {
  errors: number;
  warnings: number;
  notices: number;
  messages: ValidationMessage[];
}
