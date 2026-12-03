import type { IconName } from '@mozilla/lit-web-components';
import { css, html, LitElement, nothing } from 'lit';
import { customElement, property } from 'lit/decorators.js';
import {
  ADDON_STATUS,
  type Addon,
  type PromotedCategory,
  resolveListingState,
} from '../../data';

export const PROMOTED: Record<
  PromotedCategory,
  { label: string; icon: IconName }
> = {
  line: { label: 'By Firefox', icon: 'logo-firefox' },
  recommended: { label: 'Recommended', icon: 'shield-checkmark' },
};

// Like the old Developer Hub, only claim the badge while the listing is live.
export function promotedBadges(addon: Addon) {
  if (
    resolveListingState(addon.status, addon.visibility) !== ADDON_STATUS.public
  ) {
    return nothing;
  }
  return addon.promoted?.map(
    (c) => html`<promoted-badge category=${c}></promoted-badge>`,
  );
}

@customElement('promoted-badge')
export class PromotedBadge extends LitElement {
  @property() category: PromotedCategory = 'recommended';

  static styles = css`
    :host {
      display: contents;
    }
  `;

  render() {
    const { label, icon } = PROMOTED[this.category];
    return html`
      <moz-status-badge type="neutral" icon-start=${icon} exportparts="badge">
        ${label}
      </moz-status-badge>
    `;
  }
}

declare global {
  interface HTMLElementTagNameMap {
    'promoted-badge': PromotedBadge;
  }
}
