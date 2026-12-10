import { afterEach, describe, expect, it } from 'vitest';
import { useUi } from './ui';

afterEach(() => useUi.getState().setTheme('system'));

describe('theme choice (UI-3)', () => {
  it('sets data-theme on <html> and remembers the choice', () => {
    useUi.getState().setTheme('dark');
    expect(document.documentElement.getAttribute('data-theme')).toBe('dark');
    expect(localStorage.getItem('kai.theme')).toBe('dark');
    expect(useUi.getState().theme).toBe('dark');

    useUi.getState().setTheme('light');
    expect(document.documentElement.getAttribute('data-theme')).toBe('light');
  });

  it('system removes the attribute so CSS follows the OS', () => {
    useUi.getState().setTheme('dark');
    useUi.getState().setTheme('system');
    expect(document.documentElement.hasAttribute('data-theme')).toBe(false);
    expect(localStorage.getItem('kai.theme')).toBeNull();
  });
});
