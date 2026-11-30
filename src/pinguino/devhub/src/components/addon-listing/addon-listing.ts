import { html, LitElement } from 'lit';
import { customElement, property } from 'lit/decorators.js';
import { BASE } from '../../base';
import type { Addon } from '../../data';
import { addonKind } from '../../data/statuses';
// Registering the section cards (side-effect imports) so the shell can render
// them by tag name.
import './authors-card';
import './graphic-assets-card';
import './listing-details-card';
import './technical-details-card';
import { sharedStyles } from './section-card';
import { SECTIONS_BY_TYPE, type SectionId } from './sections';

// Shell for the Listing Details (edit) tab: a section nav plus the one section
// card for the active route. Each card owns its own edit/save state, so leaving
// a section (swapping the child element) drops any unsaved edits for free.
@customElement('addon-listing')
export class AddonListing extends LitElement {
  @property({ attribute: false }) addon!: Addon;
  // Which section (card) to show; each is its own page under the edit tab.
  @property() section?: string;

  static styles = sharedStyles;

  get #activeSection(): SectionId {
    const sections = SECTIONS_BY_TYPE[addonKind(this.addon.type)];
    return (sections.find((s) => s.id === this.section) ?? sections[0]).id;
  }

  #activeCard() {
    const a = this.addon;
    switch (this.#activeSection) {
      case 'graphics':
        return html`<graphic-assets-card .addon=${a}></graphic-assets-card>`;
      case 'authors':
        return html`<authors-card .addon=${a}></authors-card>`;
      case 'technical-details':
        return html`<technical-details-card
          .addon=${a}
        ></technical-details-card>`;
      default:
        return html`<listing-details-card
          .addon=${a}
        ></listing-details-card>`;
    }
  }

  render() {
    const a = this.addon;
    return html`
      <div class="layout">
        <h3 class="nav-heading">Details</h3>
        <moz-page-nav .current=${this.#activeSection} label="Listing sections">
          ${SECTIONS_BY_TYPE[addonKind(a.type)].map(
            (s) => html`<moz-page-nav-button
              value=${s.id}
              href="${BASE}/addon/${a.slug}/edit/${s.id}"
              icon-start=${s.icon}
              >${s.title}</moz-page-nav-button
            >`,
          )}
        </moz-page-nav>

        <div class="cards">${this.#activeCard()}</div>
      </div>
    `;
  }
}

declare global {
  interface HTMLElementTagNameMap {
    'addon-listing': AddonListing;
  }
}
