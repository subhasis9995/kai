import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { CommandPalette, pageTitle } from './CommandPalette';
import { useUi } from '@/store/ui';
import { mockFetch, ndjson, renderWithClient } from '@/test/utils';

const navigate = vi.fn();
vi.mock('@tanstack/react-router', async (orig) => ({ ...(await orig<Record<string, unknown>>()), useNavigate: () => navigate }));

const empty = { cards: [], memories: [], chats: [], tasks: [] };

beforeEach(() => act(() => useUi.setState({ paletteOpen: true, toasts: [] })));
afterEach(() => {
  vi.unstubAllGlobals();
  navigate.mockReset();
  act(() => useUi.setState({ paletteOpen: false, toasts: [] }));
});

const type = (text: string) => fireEvent.change(screen.getByRole('combobox'), { target: { value: text } });
const option = (name: RegExp) => screen.getByRole('option', { name });

describe('CommandPalette navigation', () => {
  it('lists every page, including ones not in the sidebar, and opens one', () => {
    mockFetch({ 'GET /api/search': () => empty });
    renderWithClient(<CommandPalette />);
    for (const label of [/today/i, /activity/i, /blog/i, /to-do/i, /routines/i, /watches/i, /^go to: tasks$/i, /computer/i]) {
      expect(option(label)).toBeInTheDocument();
    }
    fireEvent.click(within(option(/routines/i)));
    expect(navigate).toHaveBeenCalledWith({ to: '/routines', params: undefined });
  });

  it('typing a page name and pressing Enter goes there', () => {
    mockFetch({ 'GET /api/search': () => empty });
    renderWithClient(<CommandPalette />);
    type('watch');
    fireEvent.keyDown(screen.getByRole('combobox'), { key: 'Enter' });
    expect(navigate).toHaveBeenCalledWith({ to: '/watches', params: undefined });
  });
});

describe('CommandPalette quick capture', () => {
  it('New note saves the typed text and toasts', async () => {
    const calls = mockFetch({ 'GET /api/search': () => empty, 'POST /api/notes': () => ({ id: 'n1', title: 'buy milk' }) });
    renderWithClient(<CommandPalette />);
    type('buy milk');
    fireEvent.click(within(option(/new note/i)));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url === '/api/notes')).toBe(true));
    expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ title: 'buy milk' });
    await waitFor(() => expect(useUi.getState().toasts.some((t) => t.title === 'Note saved')).toBe(true));
    expect(useUi.getState().paletteOpen).toBe(false);
  });

  it('Research starts deep research and opens the report', async () => {
    const calls = mockFetch({ 'GET /api/search': () => empty, 'POST /api/research': () => ({ id: 'r7', title: 'EV market' }) });
    renderWithClient(<CommandPalette />);
    type('EV market');
    fireEvent.click(within(option(/^research/i)));
    await waitFor(() => expect(navigate).toHaveBeenCalledWith({ to: '/research/$reportId', params: { reportId: 'r7' } }));
    expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ topic: 'EV market' });
    expect(useUi.getState().toasts.some((t) => t.title === 'Research started')).toBe(true);
  });

  it('Study starts a course and opens it', async () => {
    const calls = mockFetch({ 'GET /api/search': () => empty, 'POST /api/study/courses': () => ({ outcome: 'started', id: 'c3', title: 'Docker' }) });
    renderWithClient(<CommandPalette />);
    type('Docker networking');
    fireEvent.click(within(option(/^study/i)));
    await waitFor(() => expect(navigate).toHaveBeenCalledWith({ to: '/study/$courseId', params: { courseId: 'c3' } }));
    expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ text: 'Docker networking' });
  });

  it('Ask Kai creates a chat, sends the text and opens the chat', async () => {
    const calls = mockFetch({
      'GET /api/search': () => empty,
      'POST /api/chat/sessions': () => ({ id: 's5' }),
      'POST /api/chat/sessions/s5/messages': () => ndjson([{ type: 'status', text: 'Thinking…' }]),
    });
    renderWithClient(<CommandPalette />);
    type('what is on today?');
    fireEvent.click(within(option(/ask kai/i)));
    await waitFor(() => expect(navigate).toHaveBeenCalledWith({ to: '/chat/$sid', params: { sid: 's5' } }));
    expect((calls.find((c) => c.url.endsWith('/messages'))?.body as { text: string }).text).toBe('what is on today?');
  });
});

/** The clickable button inside an option row. */
function within(li: HTMLElement): HTMLElement {
  return li.querySelector('button') ?? li;
}

describe('pageTitle (phone top bar)', () => {
  it('uses the longest matching page label', () => {
    expect(pageTitle('/today')).toBe('Today');
    expect(pageTitle('/settings/memory')).toBe('Memory');
    expect(pageTitle('/settings/profile')).toBe('Settings');
    expect(pageTitle('/research/abc')).toBe('Research');
    expect(pageTitle('/reviews/3')).toBe('Activity');
    expect(pageTitle('/welcome')).toBe('Welcome');
  });
});
