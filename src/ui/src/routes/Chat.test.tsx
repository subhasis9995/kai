import { screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Chat } from './Chat';
import { mockFetch, renderWithClient } from '@/test/utils';

vi.mock('@tanstack/react-router', () => ({ useNavigate: () => vi.fn(), useParams: () => ({ sid: 'open' }) }));
vi.mock('@/features/chat/ChatPanel', () => ({ ChatPanel: () => null }));

afterEach(() => vi.unstubAllGlobals());

const row = (id: string, over: Record<string, unknown> = {}) => ({ id, title: `Chat ${id}`, task_id: null, created_at: 'x', updated_at: 'x', archived: 0, running: false, unread: false, ...over });

describe('Chat sidebar dots (PI-40)', () => {
  it('shows a running dot, an unread dot for other chats only, and none for the open chat', async () => {
    mockFetch({
      'GET /api/chat/sessions': () => ({ sessions: [row('busy', { running: true }), row('new', { unread: true }), row('open', { unread: true }), row('quiet')] }),
      'GET /api/threads': () => ({ main: null, threads: [] }),
    });
    renderWithClient(<Chat />);
    await screen.findByText('Chat busy');
    expect(screen.getAllByTitle('Generating reply…')).toHaveLength(1);
    expect(screen.getAllByLabelText('New reply')).toHaveLength(1);
  });
});
