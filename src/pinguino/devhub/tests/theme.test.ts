import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// The preference is read once at import, so each test gets a fresh module.
async function load() {
  vi.resetModules();
  return await import('../src/theme');
}

beforeEach(() => localStorage.clear());
afterEach(() => {
  localStorage.clear();
  document.documentElement.style.colorScheme = '';
});

describe('theme', () => {
  it("follows the device until a choice is saved, ignoring values it doesn't know", async () => {
    expect((await load()).getTheme()).toBe('auto');
    localStorage.setItem('amo_theme', 'sepia');
    expect((await load()).getTheme()).toBe('auto');
  });

  it('picks up the choice made on AMO', async () => {
    localStorage.setItem('amo_theme', 'dark');
    const { getTheme } = await load();
    expect(getTheme()).toBe('dark');
    expect(document.documentElement.style.colorScheme).toBe('dark');
  });

  it('saves a choice where AMO reads it and re-renders hosts', async () => {
    const { setTheme, ThemeController } = await load();
    const host = {
      addController: vi.fn(),
      removeController: vi.fn(),
      requestUpdate: vi.fn(),
      updateComplete: Promise.resolve(true),
    };
    const controller = new ThemeController(host);
    controller.hostConnected();

    setTheme('light');
    expect(localStorage.getItem('amo_theme')).toBe('light');
    expect(controller.value).toBe('light');
    expect(document.documentElement.style.colorScheme).toBe('light');
    expect(host.requestUpdate).toHaveBeenCalledTimes(1);

    setTheme('auto');
    expect(document.documentElement.style.colorScheme).toBe('');
  });

  it('follows a change made in another tab', async () => {
    const { getTheme } = await load();
    localStorage.setItem('amo_theme', 'dark');
    dispatchEvent(new StorageEvent('storage', { key: 'amo_theme' }));
    expect(getTheme()).toBe('dark');
  });
});
