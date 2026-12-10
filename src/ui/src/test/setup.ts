import '@testing-library/jest-dom/vitest';
import { afterEach } from 'vitest';
import { cleanup, configure } from '@testing-library/react';

// findBy*/waitFor wait up to 10 s: the default 1 s is too short when the whole suite runs in parallel.
configure({ asyncUtilTimeout: 10000 });
afterEach(() => cleanup());

// jsdom lacks these; components use them.
Element.prototype.scrollTo = (() => {}) as typeof Element.prototype.scrollTo;
window.matchMedia ??= ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {}, dispatchEvent: () => false, onchange: null })) as unknown as typeof window.matchMedia;
