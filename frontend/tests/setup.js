import '@testing-library/jest-dom';

// jsdom does not implement scrollIntoView (used by ChatInterface auto-scroll).
if (typeof window !== 'undefined' && window.HTMLElement && !window.HTMLElement.prototype.scrollIntoView) {
  window.HTMLElement.prototype.scrollIntoView = () => {};
}

// jsdom has no scrollTo either (used when navigating between pages).
if (typeof window !== 'undefined') {
  window.scrollTo = () => {};
}
