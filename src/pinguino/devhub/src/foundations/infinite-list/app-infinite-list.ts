import '@lit-labs/virtualizer';
import type { VisibilityChangedEvent } from '@lit-labs/virtualizer/events.js';
import { css, html, LitElement, nothing, type PropertyValues } from 'lit';
import { customElement, property, query } from 'lit/decorators.js';

// A virtualized, infinitely scrolling list. It renders only the rows in view
// and fires `load-more` as the reader nears the last loaded row.
// The owner fetches the next page and appends it to `items`.
@customElement('app-infinite-list')
export class AppInfiniteList<T = unknown> extends LitElement {
  @property({ attribute: false }) items: T[] = [];
  @property({ attribute: false }) renderItem: (
    item: T,
    index: number,
  ) => unknown = () => nothing;
  @property({ type: Boolean, attribute: 'has-more' }) hasMore = false;
  @property({ type: Boolean }) loading = false;
  @property({ type: Number }) threshold = 5;
  @property({ type: Number }) columns = 1;
  @property({ type: Number }) preview?: number;
  @property({ type: Boolean, reflect: true }) expanded = false;
  @property({ type: Boolean, reflect: true }) inverted = false;

  #previewRows: T[][] = [];
  #rows: T[][] = [];

  // Hack to make animations work with the infinite-list virtualizer.
  #resizeObserver = new ResizeObserver(() => {
    const height = this.previewElement?.offsetHeight ?? 0;
    this.viewport?.style.setProperty('--preview-height', `${height}px`);
  });

  @query('.preview') private previewElement?: HTMLElement;
  @query('.viewport') private viewport?: HTMLElement;
  @query('lit-virtualizer') private virtualizer?: HTMLElement;

  static styles = css`
    :host {
      display: flex;
      flex-direction: column;
      min-height: 0;
    }
    .view {
      position: relative;
      display: flex;
      flex-direction: column;
      min-height: 0;
      flex: 1;
    }
    .viewport {
      flex: 1;
      min-height: 0;
      overflow: auto;
    }
    lit-virtualizer {
      flex: 0 0 auto;
    }
    .row {
      box-sizing: border-box;
      display: grid;
      gap: var(--infinite-list-gap, var(--space-large));
      grid-template-columns: repeat(var(--columns), minmax(0, 1fr));
      width: 100%;
      padding-block-end: var(--infinite-list-gap, var(--space-large));
    }
    @media (max-width: 600px) {
      .row {
        grid-template-columns: 1fr;
      }
    }
    /* Expanded */
    :host([expanded]) .viewport {
      max-height: calc(
        var(--preview-height) * 1.5
      );
      animation: expand 0.4s ease;
    }
    @keyframes expand {
      from {
        max-height: var(--preview-height);
      }
    }
    :host([expanded]) .view::after {
      content: '';
      position: absolute;
      inset-inline: 0;
      bottom: 0;
      height: var(--space-xxlarge, 3rem);
      background: linear-gradient(
        to top,
        var(--background-color-box, transparent),
        transparent
      );
      pointer-events: none;
    }
    .more {
      display: flex;
      flex: 0 0 auto;
      justify-content: center;
      margin-block-start: var(--space-medium);
    }
    /* Inverted */
    :host([inverted]) .viewport {
      display: flex;
      flex-direction: column;
      overflow: visible;
    }
    :host([inverted]) lit-virtualizer {
      flex: 1;
      min-height: 0;
      scale: 1 -1;
    }
    :host([inverted]) .row > * {
      scale: 1 -1;
    }
  `;

  connectedCallback() {
    super.connectedCallback();
    if (this.previewElement) this.#resizeObserver.observe(this.previewElement);
  }

  disconnectedCallback() {
    super.disconnectedCallback();
    this.#resizeObserver.disconnect();
  }

  protected firstUpdated() {
    if (this.previewElement) this.#resizeObserver.observe(this.previewElement);
  }

  protected willUpdate(changed: PropertyValues<this>) {
    if (
      !changed.has('items') &&
      !changed.has('columns') &&
      !changed.has('preview')
    ) {
      return;
    }
    const { columns, items } = this;
    const rows = Array.from(
      { length: Math.ceil(items.length / columns) },
      (_, rowIndex) =>
        items.slice(rowIndex * columns, (rowIndex + 1) * columns),
    );
    const previewRows = Math.ceil((this.preview ?? 0) / columns);
    this.#previewRows = rows.slice(0, previewRows);
    this.#rows = rows.slice(previewRows);
  }

  #onVisibilityChanged(e: VisibilityChangedEvent) {
    const lastRow = this.#previewRows.length + e.last;
    const lastItem = (lastRow + 1) * this.columns - 1;
    if (
      lastItem >= this.items.length - this.threshold &&
      this.hasMore &&
      !this.loading
    ) {
      this.dispatchEvent(new Event('load-more'));
    }
  }

  #onInvert = (e: WheelEvent) => {
    if (!this.#scroller) return;
    e.preventDefault();
    this.#scroller.scrollTop -= e.deltaY;
  };

  get #collapsed() {
    return this.preview !== undefined && !this.expanded;
  }

  get #scroller() {
    return this.inverted ? this.virtualizer : this.viewport;
  }

  scrollToStart() {
    this.#scroller?.scrollTo({ top: 0 });
  }

  #toggle() {
    this.expanded = !this.expanded;
    if (!this.expanded) this.scrollToStart();
  }

  render() {
    const renderRow = (row: T[], index: number) =>
      html`<div class="row">
      ${row.map((item, i) => this.renderItem(item, index * this.columns + i))}
    </div>`;
    return html`
      <div part="view" class="view">
        <div
          class="viewport"
          style="--columns: ${this.columns}"
          @wheel=${this.inverted ? this.#onInvert : nothing}
        >
          <div class="preview">${this.#previewRows.map(renderRow)}</div>
          ${
            this.#collapsed
              ? nothing
              : html`<lit-virtualizer
                  ?scroller=${this.inverted}
                  .items=${this.#rows}
                  .renderItem=${(row: T[], index: number) =>
                    renderRow(row, this.#previewRows.length + index)}
                  @visibilityChanged=${this.#onVisibilityChanged}
                ></lit-virtualizer>`
          }
        </div>
      </div>
      ${
        this.preview && this.items.length > this.preview
          ? html`<div class="more">
              <moz-button
                variant="ghost"
                aria-expanded=${this.expanded}
                @click=${this.#toggle}
              >
                ${this.expanded ? 'Show less' : 'Show more'}
              </moz-button>
            </div>`
          : nothing
      }
    `;
  }
}

declare global {
  interface HTMLElementTagNameMap {
    'app-infinite-list': AppInfiniteList;
  }
}
