// Off-site destinations used by the navigation. The classic devhub builds the
// Extension Workshop ones from the EXTENSION_WORKSHOP_URL setting; pinguino has
// no Django template to read settings from, so the public host is fixed here.
const EXTENSION_WORKSHOP = 'https://extensionworkshop.com';

const DEFAULT_PARAM = {
  utm_source: 'addons.mozilla.org',
  utm_medium: 'referral',
};

export function extensionWorkshop({
  path = '/',
  param = {},
  hash = '',
}: {
  path?: string;
  param?: Record<string, string>;
  hash?: string;
} = {}): string {
  const query = new URLSearchParams({ ...DEFAULT_PARAM, ...param });
  return `${EXTENSION_WORKSHOP}${path}${query ? `?${query}` : ''}${hash}`;
}

export const ADDONS_BLOG = 'https://blog.mozilla.org/addons/';
export const ADDONS_FORUM = 'https://discourse.mozilla.org/c/add-ons';
export const PREVIEW_BLOG_POST =
  'https://blog.mozilla.org/addons/2026/11/20/unveiling-the-all-new-firefox-add-on-developer-hub/';
