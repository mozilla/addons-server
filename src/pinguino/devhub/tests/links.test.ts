import { describe, expect, it } from 'vitest';
import { extensionWorkshop } from '../src/links';

const UTM = 'utm_source=addons.mozilla.org&utm_medium=referral';

describe('extensionWorkshop', () => {
  it('links to the root with the default params', () => {
    expect(extensionWorkshop()).toBe(`https://extensionworkshop.com/?${UTM}`);
  });

  it('appends the path', () => {
    expect(extensionWorkshop({ path: '/documentation/publish/' })).toBe(
      `https://extensionworkshop.com/documentation/publish/?${UTM}`,
    );
  });

  it('adds any defined params', () => {
    expect(extensionWorkshop({ param: { utm_content: 'hello' } })).toBe(
      `https://extensionworkshop.com/?${UTM}&utm_content=hello`,
    );
  });

  it('puts the hash after the query string', () => {
    expect(
      extensionWorkshop({
        path: '/foo/',
        hash: '#header',
      }),
    ).toBe(`https://extensionworkshop.com/foo/?${UTM}#header`);
  });
});
