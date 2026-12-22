import { css, html, LitElement, nothing, type PropertyValues } from 'lit';
import { customElement, state } from 'lit/decorators.js';
import {
  arrange,
  buildCommands,
  type Command,
  currentAddonSlug,
} from '../commands';
import { addonQuery, addonsQuery, profileQuery } from '../data';
import { navigateTo } from '../utils/helper';

const OPEN_EVENT = 'command-palette:open';
const RECENT_KEY = 'pinguino:command-palette:recent';
const MAX_RECENT = 5;

const IS_MAC = /Mac|iPhone|iPad/.test(navigator.platform);

export const SHORTCUT_LABEL = IS_MAC ? '⌘K' : 'Ctrl+K';

export function openCommandPalette() {
  window.dispatchEvent(new Event(OPEN_EVENT));
}

function readRecent(): string[] {
  try {
    const ids = JSON.parse(localStorage.getItem(RECENT_KEY) ?? '[]');
    return Array.isArray(ids) ? ids.filter((id) => typeof id === 'string') : [];
  } catch {
    return [];
  }
}

function remember(id: string) {
  const ids = [id, ...readRecent().filter((r) => r !== id)];
  try {
    localStorage.setItem(RECENT_KEY, JSON.stringify(ids.slice(0, MAX_RECENT)));
  } catch {
    // Storage can be full or blocked; recents are a nicety.
  }
}

const isEditable = (path: EventTarget[]) =>
  path.some(
    (n) =>
      n instanceof HTMLElement &&
      (n.isContentEditable ||
        ['INPUT', 'TEXTAREA', 'SELECT'].includes(n.tagName)),
  );

/**
 * Site-wide quick navigation, opened with Cmd/Ctrl+K or `/`. Mounted once in
 * the app shell; anything else opens it with openCommandPalette().
 */
@customElement('command-palette')
export class CommandPalette extends LitElement {
  static styles = css`
    moz-dialog::part(dialog) {
      --palette-max-block-size: min(76vh, 40rem);
      inline-size: min(90vw, 40rem);
      max-block-size: var(--palette-max-block-size);
      margin-block-start: 12vh;
      overflow: hidden;
    }
    /* Sized to the dialog so only the results scroll, between a fixed search
     * field and hint. */
    .palette {
      display: flex;
      flex-direction: column;
      max-block-size: calc(
        var(--palette-max-block-size) - 2 * var(--dialog-padding)
      );
    }
    .search {
      display: flex;
      align-items: center;
      gap: var(--space-small);
      padding-inline: var(--space-medium);
      border: var(--border-width) solid var(--border-color-interactive);
      border-radius: var(--border-radius-medium);
    }
    .search:focus-within {
      outline: var(--focus-outline);
      outline-offset: var(--focus-outline-offset);
    }
    input {
      flex: 1;
      min-inline-size: 0;
      padding-block: var(--space-medium);
      border: none;
      outline: none;
      background: none;
      color: inherit;
      font: inherit;
    }
    [role='listbox'] {
      flex: 1;
      min-block-size: 0;
      overflow-y: auto;
      margin-block-start: var(--space-small);
    }
    .group-label {
      margin: var(--space-medium) var(--space-small) var(--space-xsmall);
      font-size: var(--font-size-small);
      font-weight: 600;
      color: var(--text-color-deemphasized);
    }
    [role='option'] {
      display: flex;
      align-items: center;
      gap: var(--space-small);
      padding: var(--space-small);
      border-radius: var(--border-radius-medium);
      cursor: pointer;
    }
    [role='option'][aria-selected='true'] {
      background: var(--background-color-list-item-hover);
      color: var(--text-color-list-item-hover);
    }
    .label {
      flex: 1;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .empty,
    .hint {
      color: var(--text-color-deemphasized);
    }
    .empty {
      padding: var(--space-large) var(--space-small);
      text-align: center;
    }
    .hint {
      margin: var(--space-small) 0 0;
      font-size: var(--font-size-small);
    }
  `;

  @state() private open = false;
  @state() private query = '';
  @state() private active = 0;

  // The lists aren't fetched until the palette is first wanted, so pages that
  // never open it don't pay for them.
  #wanted = false;
  #profile = profileQuery(this);
  #enabled = () => this.#wanted && Boolean(this.#profile().data);
  #extensions = addonsQuery(this, 'extension', this.#enabled);
  #themes = addonsQuery(this, 'theme', this.#enabled);
  #current = addonQuery(this, () =>
    this.#enabled() ? (currentAddonSlug(location.pathname) ?? '') : '',
  );

  #onKeydown = (e: KeyboardEvent) => {
    if (e.isComposing || e.defaultPrevented) return;
    const path = e.composedPath();
    // Another modal owns the keyboard; opening over it would stack dialogs.
    const inOtherDialog =
      !path.includes(this) &&
      path.some((n) => n instanceof HTMLDialogElement && n.open);
    if (inOtherDialog || e.altKey) return;

    const mod = IS_MAC ? e.metaKey && !e.ctrlKey : e.ctrlKey && !e.metaKey;
    // Shift is only rejected here: many layouts need it to type `/`.
    if (mod && !e.shiftKey && e.key.toLowerCase() === 'k') {
      // Overrides Firefox's focus-the-search-bar; it isn't a reserved shortcut.
      e.preventDefault();
      if (this.open) this.#close();
      else this.show();
    } else if (
      e.key === '/' &&
      !this.open &&
      !e.ctrlKey &&
      !e.metaKey &&
      !isEditable(path)
    ) {
      e.preventDefault();
      this.show();
    }
  };

  #onOpenEvent = () => this.show();
  #onPopState = () => this.#close();

  connectedCallback() {
    super.connectedCallback();
    window.addEventListener('keydown', this.#onKeydown);
    window.addEventListener(OPEN_EVENT, this.#onOpenEvent);
    window.addEventListener('popstate', this.#onPopState);
  }

  disconnectedCallback() {
    super.disconnectedCallback();
    window.removeEventListener('keydown', this.#onKeydown);
    window.removeEventListener(OPEN_EVENT, this.#onOpenEvent);
    window.removeEventListener('popstate', this.#onPopState);
  }

  show() {
    this.#wanted = true;
    this.open = true;
  }

  #close() {
    this.open = false;
    this.query = '';
    this.active = 0;
  }

  get #groups() {
    const addons = [
      ...(this.#extensions().data?.pages ?? []).flatMap((p) => p.results),
      ...(this.#themes().data?.pages ?? []).flatMap((p) => p.results),
    ];
    const commands = buildCommands({ addons, current: this.#current().data });
    return arrange(commands, this.query, readRecent());
  }

  #run(command: Command, newTab = false) {
    remember(command.id);
    this.#close();
    if (command.external || newTab) {
      window.open(command.href, '_blank', 'noopener');
    } else {
      navigateTo(command.href);
    }
  }

  #onDialogKeydown(e: KeyboardEvent, results: Command[]) {
    switch (e.key) {
      case 'ArrowDown':
      case 'ArrowUp': {
        e.preventDefault();
        if (!results.length) return;
        const step = e.key === 'ArrowDown' ? 1 : -1;
        this.active = (this.active + step + results.length) % results.length;
        break;
      }
      case 'Enter': {
        const command = results[this.active];
        if (!command) return;
        e.preventDefault();
        this.#run(command, e.metaKey || e.ctrlKey);
        break;
      }
      // Not dismissable, so moz-dialog doesn't draw a header just for its
      // close button; Escape and the backdrop are handled here instead.
      case 'Escape':
        e.preventDefault();
        this.#close();
        break;
    }
  }

  protected updated(changed: PropertyValues) {
    if (changed.has('active') || changed.has('query')) {
      this.renderRoot
        .querySelector('[aria-selected="true"]')
        ?.scrollIntoView({ block: 'nearest' });
    }
  }

  #option(command: Command, index: number) {
    return html`<div
      role="option"
      id="option-${index}"
      aria-selected=${index === this.active ? 'true' : 'false'}
      @pointermove=${() => {
        this.active = index;
      }}
      @click=${(e: MouseEvent) => this.#run(command, e.metaKey || e.ctrlKey)}
    >
      ${command.icon ? html`<moz-icon name=${command.icon}></moz-icon>` : nothing}
      <span class="label">${command.label}</span>
      ${command.external ? html`<moz-icon name="external-link"></moz-icon>` : nothing}
    </div>`;
  }

  render() {
    if (!this.#wanted) return nothing;
    const groups = this.#groups;
    const results = groups.flatMap((g) => g.commands);
    let index = 0;
    return html`<moz-dialog
      label="Search the Developer Hub"
      ?open=${this.open}
      @keydown=${(e: KeyboardEvent) => this.#onDialogKeydown(e, results)}
      @click=${(e: MouseEvent) => {
        // A click on the backdrop lands on the <dialog> itself.
        if (e.composedPath()[0] instanceof HTMLDialogElement) this.#close();
      }}
    >
      <div class="palette">
      <div class="search">
        <moz-icon name="search"></moz-icon>
        <input
          type="text"
          role="combobox"
          aria-label="Search add-ons and pages"
          aria-expanded="true"
          aria-controls="results"
          aria-autocomplete="list"
          aria-activedescendant=${results.length ? `option-${this.active}` : nothing}
          placeholder="Search add-ons and pages"
          autocomplete="off"
          spellcheck="false"
          autofocus
          .value=${this.query}
          @input=${(e: InputEvent) => {
            this.query = (e.target as HTMLInputElement).value;
            this.active = 0;
          }}
        />
      </div>
      <div id="results" role="listbox" aria-label="Results">
        ${groups.map(
          (group, g) => html`<div role="group" aria-labelledby="group-${g}">
            <div class="group-label" id="group-${g}">${group.label}</div>
            ${group.commands.map((command) => this.#option(command, index++))}
          </div>`,
        )}
      </div>
      ${
        results.length
          ? nothing
          : html`<p class="empty">No results for “${this.query}”</p>`
      }
      <p class="hint">↑↓ to move · Enter to open · Esc to close</p>
      </div>
    </moz-dialog>`;
  }
}

declare global {
  interface HTMLElementTagNameMap {
    'command-palette': CommandPalette;
  }
}
