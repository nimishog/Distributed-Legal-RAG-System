import '@testing-library/jest-dom';

// Node 25+ has its own Web Storage globals, and without --localstorage-file
// its localStorage is undefined. It shadows jsdom's, so every test touching
// storage would fail. Put jsdom's storage back.
if (globalThis.jsdom?.window) {
  for (const name of ['localStorage', 'sessionStorage']) {
    Object.defineProperty(globalThis, name, {
      value: globalThis.jsdom.window[name],
      configurable: true,
      writable: true,
    });
  }
}

// jsdom does not implement scrollIntoView (used by ChatInterface auto-scroll).
if (typeof window !== 'undefined' && window.HTMLElement && !window.HTMLElement.prototype.scrollIntoView) {
  window.HTMLElement.prototype.scrollIntoView = () => {};
}

// jsdom has no scrollTo either (used when navigating between pages).
if (typeof window !== 'undefined') {
  window.scrollTo = () => {};
}
