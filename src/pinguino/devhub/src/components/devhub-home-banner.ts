import { css, html, LitElement } from 'lit';
import { customElement, state } from 'lit/decorators.js';
import { when } from 'lit/directives/when.js';
import { BASE } from '../base';
import { PREVIEW_BLOG_POST } from '../links';

// Records the dismissal client-side so the preview card stays swapped out
const PREVIEW_DISMISS_KEY = 'devhub-preview-banner-dismissed';

const hasDismissed = (key: string): boolean =>
  localStorage.getItem(key) === '1';

const recordDismissal = (key: string): void => {
  localStorage.setItem(key, '1');
};

@customElement('devhub-home-banner')
export class DevhubHomeBanner extends LitElement {
  static styles = css`
    :host {
      display: block;
    }
    moz-page-header {
      display: block;
      margin-block: var(--space-xxlarge);
    }
    .preview-banner {
      margin-block: 1em;
    }
    .preview-banner-content {
      display: flex;
      align-items: center;
      gap: var(--space-large);
      margin-left: 5rem;
    }
    .preview-banner-text {
      flex: 1;
      display: flex;
      flex-direction: column;
      gap: var(--space-small);
    }
    .preview-banner-header {
      font-size: var(--font-size-heading-xlarge);
      font-weight: var(--font-weight-heading);
    }
    .preview-banner-message a {
      text-decoration: none;
    }
    moz-illustration {
      flex: none;
      width: 10rem;
    }
    .preview-banner-dismiss {
      flex: none;
      align-self: flex-start;
    }
  `;

  @state() private previewDismissed = hasDismissed(PREVIEW_DISMISS_KEY);

  #dismissPreview = () => {
    recordDismissal(PREVIEW_DISMISS_KEY);
    this.previewDismissed = true;
  };

  #getPreviewBanner = () => {
    return html`<div class="preview-banner">
      <moz-card id="preview-banner-card" heading="" spacing="default" appearance="default">
        <div class="preview-banner-content">
          <div class="preview-banner-text">
            <div class="preview-banner-header">
              You’re previewing the new Developer Hub
            </div>
            <div class="preview-banner-message">
              It’s still a work in progress.
              The workflow for building and managing add-ons will stay the same, but we’ll
              gradually roll out features with the new design.
              The previous version is still available.
              <a href="${PREVIEW_BLOG_POST}" target="external">Learn more</a>
            </div>
          </div>
          <moz-illustration name="pic-star-flame" label=""></moz-illustration>
          <moz-button
            class="preview-banner-dismiss"
            variant="ghost"
            icon-only="Dismiss"
            icon-start="close"
            @click=${this.#dismissPreview}
          ></moz-button>
        </div>
      </moz-card>
    </div>`;
  };

  render() {
    return html`
      ${when(!this.previewDismissed, this.#getPreviewBanner)}
      <moz-page-header
        heading="Welcome to the Developer Hub."
        description="Manage your Firefox add-ons, track reviews, and publish updates."
      >
      <moz-button slot="actions" variant="primary" size="large"
      href="${BASE}/addon/submit">
        Submit a new add-on
      </moz-button>
      </moz-page-header>
    `;
  }
}

declare global {
  interface HTMLElementTagNameMap {
    'devhub-home-banner': DevhubHomeBanner;
  }
}
