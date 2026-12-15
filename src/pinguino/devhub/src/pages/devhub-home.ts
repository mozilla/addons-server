import type { IconName } from '@mozilla/lit-web-components';
import { css, html, LitElement, nothing } from 'lit';
import { customElement } from 'lit/decorators.js';
import '../components/addon-card';
import '../components/devhub-home-banner';
import '../components/submit-card';
import '../components/update-card';
import { BASE } from '../base';
import type { Addon, AddonKind, AddonsQuery, Update } from '../data';
import { activityInfiniteQuery, addonsQuery } from '../data';
import '../foundations/infinite-list';
import { setPageTitle } from '../page-title';

interface Group {
  title: string;
  icon: IconName;
  submitLabel: string;
  submitLink: string;
}

const GROUPS: Record<AddonKind, Group> = {
  extension: {
    title: 'Extensions',
    icon: 'extension',
    submitLabel: 'Submit new extension',
    submitLink: `${BASE}/addon/submit/`,
  },
  theme: {
    title: 'Themes',
    icon: 'themes',
    submitLabel: 'Submit new theme',
    submitLink: `${BASE}/addon/submit/theme/`,
  },
};

const PREVIEW_SIZE = 4;

@customElement('devhub-home')
export class DevhubHome extends LitElement {
  #extensions = addonsQuery(this, 'extension');
  #themes = addonsQuery(this, 'theme');
  #updates = activityInfiniteQuery(this);

  connectedCallback() {
    super.connectedCallback();
    setPageTitle();
  }

  static styles = css`
    :host {
      display: block;
    }
    .section {
      padding: var(--space-xlarge);
      background-color: var(--background-color-box);
      border-radius: var(--border-radius-medium);
    }
    .count {
      display: flex;
      gap: var(--space-small);
      align-items: center;
      margin: 0 0 var(--space-medium);
      font-size: 0.85rem;
      color: var(--text-color-deemphasized, GrayText);
    }
    .feed-column {
      height: 1030px;
    }
    .feed {
      height: 100%;
      box-sizing: border-box;
    }
    .feed-scroller {
      flex: 1;
    }
    .empty-updates {
      display: flex;
      flex: 1;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      gap: var(--space-medium);
      padding: var(--space-xxlarge) var(--space-large);
      text-align: center;
      color: var(--text-color-deemphasized, GrayText);

      > * {
        margin: 0;
      }

      moz-illustration {
        width: 110px;
        rotate: 30deg;
        margin: 30px;
      }
    }
  `;

  render() {
    return html`
      <devhub-home-banner></devhub-home-banner>

      <app-grid columns-md="1" gap="xlarge">
        <div style="grid-column: span 8">
          <app-stack gap="xlarge">
            ${this.#group('extension', this.#extensions)}
            ${this.#group('theme', this.#themes)}
          </app-stack>
        </div>
        <div class="feed-column" style="grid-column: span 4">${this.#feed()}</div>
      </app-grid>
    `;
  }

  // Each section owns its request, so one kind failing or still loading leaves
  // the other readable.
  #group(kind: AddonKind, query: AddonsQuery) {
    const { title, icon, submitLabel, submitLink } = GROUPS[kind];
    const { data, isError, isPending, hasNextPage, isFetchingNextPage } =
      query();

    if (isError) {
      return html`
        <section class="section">
          <div class="count">
            <span>We couldn't load your ${title.toLowerCase()}.</span>
            <moz-button size="small" @click=${() => query.refetch()}>
              Retry
            </moz-button>
          </div>
        </section>
      `;
    }
    if (isPending) {
      return html`
        <section class="section">
          <p class="count">Loading your ${title.toLowerCase()}…</p>
        </section>
      `;
    }

    const addons = data.pages.flatMap((page) => page.results);
    const total = data.pages.at(0)?.count ?? addons.length;

    // Circumvent infinite scroll when add-ons fit in the preview.
    if (total <= PREVIEW_SIZE) {
      const columns = addons.length ? 2 : 1;
      return html`
        <section class="section">
          ${this.#count(icon, total, title)}
          <app-grid
            columns=${columns}
            columns-md=${columns}
            columns-sm="1"
            gap="large"
          >
            ${addons.map((a) => html`<addon-card .addon=${a}></addon-card>`)}
            <!--
            Intentional to design; submit card is only visible
            when cards don't overflow PREVIEW_SIZE.
            -->
            ${
              total < PREVIEW_SIZE
                ? html`<submit-card
                    label=${submitLabel}
                    href=${submitLink}
                  ></submit-card>`
                : nothing
            }
          </app-grid>
        </section>
      `;
    }

    return html`
      <section class="section">
        ${this.#count(icon, total, title)}
        <app-infinite-list
          class="cards"
          columns="2"
          preview=${PREVIEW_SIZE}
          .items=${addons}
          .renderItem=${(addon: Addon) =>
            html`<addon-card .addon=${addon}></addon-card>`}
          ?has-more=${hasNextPage}
          ?loading=${isFetchingNextPage}
          @load-more=${() => query.fetchNextPage()}
        ></app-infinite-list>
      </section>
    `;
  }

  #count(icon: IconName, total: number, title: string) {
    return html`
      <p class="count">
        <moz-icon name=${icon} color="accent-primary-desaturated"></moz-icon>
        ${total} ${title}
      </p>
    `;
  }

  #feed() {
    const { data, hasNextPage, isFetchingNextPage } = this.#updates();
    const pages = data?.pages ?? [];
    const updates = pages.flatMap((p) => p.items);
    if (updates.length === 0) {
      return html`
        <app-stack gap="medium" class="section feed">
          <div class="empty-updates">
            <moz-illustration name="pic-puzzle"></moz-illustration>
            <h3>All quiet for now</h3>
            Updates about your add-ons will land here.
          </div>
        </app-stack>
      `;
    }
    // The server's running total across all pages, not just the rows loaded so
    // far; every page carries it, so read it from the latest.
    const total = pages.at(-1)?.total ?? updates.length;
    return html`
      <app-stack gap="medium" class="section feed" style="gap: 0">
        <p class="count">
          ${total} Updates
        </p>
        <app-infinite-list
          class="feed-scroller"
          .items=${updates}
          .renderItem=${(u: Update) =>
            html`<update-card .item=${u}></update-card>`}
          ?has-more=${hasNextPage}
          ?loading=${isFetchingNextPage}
          @load-more=${() => this.#updates.fetchNextPage()}
        ></app-infinite-list>
      </app-stack>
    `;
  }
}

declare global {
  interface HTMLElementTagNameMap {
    'devhub-home': DevhubHome;
  }
}
