import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AddToChatButton } from './AddToChatButton';
import { mockFetch, renderWithClient } from '@/test/utils';

const navigate = vi.fn();
vi.mock('@tanstack/react-router', async (orig) => ({ ...(await orig<Record<string, unknown>>()), useNavigate: () => navigate }));
afterEach(() => {
  vi.unstubAllGlobals();
  navigate.mockReset();
});

describe('AddToChatButton (PR-02)', () => {
  it('sends the item to a chat and opens that chat', async () => {
    const calls = mockFetch({ 'POST /api/chat/share': () => ({ session_id: 's9', attachment: 'a1', duplicate: false }) });
    renderWithClient(<AddToChatButton kind="research" refId="r1" />);
    fireEvent.click(screen.getByRole('button', { name: /add to chat/i }));
    await waitFor(() => expect(navigate).toHaveBeenCalledWith({ to: '/chat/$sid', params: { sid: 's9' } }));
    expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ kind: 'research', ref: 'r1' });
  });

  it('a failure is reported and does not navigate', async () => {
    mockFetch({ 'POST /api/chat/share': () => new Response(JSON.stringify({ error: { code: 'VALIDATION', message: 'This research has no text yet.' } }), { status: 400, headers: { 'Content-Type': 'application/json' } }) });
    renderWithClient(<AddToChatButton kind="research" refId="r1" />);
    fireEvent.click(screen.getByRole('button', { name: /add to chat/i }));
    await waitFor(() => expect(screen.getByRole('button', { name: /add to chat/i })).not.toBeDisabled());
    expect(navigate).not.toHaveBeenCalled();
  });
});
