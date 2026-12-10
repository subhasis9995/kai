import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Attachment } from '@/api/attachHooks';
import { useUi } from '@/store/ui';
import { mockFetch, renderWithClient } from '@/test/utils';
import { Composer } from './Composer';

function Harness({ initial = '', sessionId = null, onShared = vi.fn(), files = [] }: { initial?: string; sessionId?: string | null; onShared?: (sid: string) => void; files?: Attachment[] }) {
  const [text, setText] = useState(initial);
  return (
    <Composer
      text={text}
      onText={setText}
      onSubmit={vi.fn()}
      streaming={false}
      onStop={vi.fn()}
      rec="idle"
      onMic={vi.fn()}
      placeholder="Message"
      files={files}
      uploads={[]}
      onFiles={vi.fn()}
      onRemoveFile={vi.fn()}
      speak={false}
      onSpeak={vi.fn()}
      sessionId={sessionId}
      onShared={onShared}
    />
  );
}

describe('Composer slash-command menu (P45-07)', () => {
  it('shows matching commands while typing the command word, hides once a space is typed', () => {
    render(<Harness />);
    const ta = screen.getByLabelText('Message');
    fireEvent.change(ta, { target: { value: '/ski' } });
    expect(screen.getByRole('listbox', { name: 'Slash commands' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: /^\/skills —/i })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: /^\/skill —/i })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: /^\/search —/i })).not.toBeInTheDocument();

    fireEvent.change(ta, { target: { value: '/skill build a thing' } });
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
  });

  it('lists /agent and /team when you type a slash', () => {
    render(<Harness />);
    const ta = screen.getByLabelText('Message');
    fireEvent.change(ta, { target: { value: '/' } });
    expect(screen.getByRole('option', { name: /^\/agent —/i })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: /^\/team —/i })).toBeInTheDocument();
    fireEvent.change(ta, { target: { value: '/age' } });   // /agent and the calendar's /agenda
    expect(screen.getByRole('option', { name: /^\/agent —/i })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: /^\/agenda —/i })).toBeInTheDocument();
  });

  it('Tab completes the highlighted command with a trailing space', () => {
    render(<Harness />);
    const ta = screen.getByLabelText('Message');
    fireEvent.change(ta, { target: { value: '/tas' } });
    fireEvent.keyDown(ta, { key: 'Tab' });
    expect(ta).toHaveValue('/task ');
  });

  it('ArrowDown moves the selection before Tab completes it', () => {
    render(<Harness />);
    const ta = screen.getByLabelText('Message');
    fireEvent.change(ta, { target: { value: '/ski' } }); // matches /skills then /skill
    fireEvent.keyDown(ta, { key: 'ArrowDown' });
    fireEvent.keyDown(ta, { key: 'Tab' });
    expect(ta).toHaveValue('/skill ');
  });

  it('clicking a command fills it in', () => {
    render(<Harness />);
    const ta = screen.getByLabelText('Message');
    fireEvent.change(ta, { target: { value: '/sea' } });
    fireEvent.click(screen.getByRole('option', { name: /^\/search —/i }));
    expect(ta).toHaveValue('/search ');
  });

  it('offers /stock (Indian stock review) when typing /sto', () => {
    render(<Harness />);
    const ta = screen.getByLabelText('Message');
    fireEvent.change(ta, { target: { value: '/sto' } });
    fireEvent.click(screen.getByRole('option', { name: /^\/stock —/i }));
    expect(ta).toHaveValue('/stock ');
  });

  it('offers /blog and /thread when typing /blo and /thre', () => {
    render(<Harness />);
    const ta = screen.getByLabelText('Message');
    fireEvent.change(ta, { target: { value: '/blo' } });
    fireEvent.click(screen.getByRole('option', { name: /^\/blog —/i }));
    expect(ta).toHaveValue('/blog ');

    fireEvent.change(ta, { target: { value: '/thre' } });
    fireEvent.click(screen.getByRole('option', { name: /^\/thread —/i }));
    expect(ta).toHaveValue('/thread ');
  });

  it('Escape dismisses the menu without touching the text', () => {
    render(<Harness />);
    const ta = screen.getByLabelText('Message');
    fireEvent.change(ta, { target: { value: '/br' } });
    expect(screen.getByRole('listbox')).toBeInTheDocument();
    fireEvent.keyDown(ta, { key: 'Escape' });
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
    expect(ta).toHaveValue('/br');
  });

  it('does not open for plain text or a completed command with an argument', () => {
    render(<Harness />);
    const ta = screen.getByLabelText('Message');
    fireEvent.change(ta, { target: { value: 'hello there' } });
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
  });
});

const library = () =>
  mockFetch({
    'GET /api/research': () => ({ reports: [{ id: 'r1', title: 'EV battery market', topic: 'ev', status: 'done', updated_at: '2026-11-03T00:00:00Z' }] }),
    'GET /api/study/courses': () => ({ courses: [{ id: 'c1', title: 'Docker networking', topic: 'docker', status: 'ready', updated: '2026-11-02T00:00:00Z' }] }),
    'GET /api/blog': () => ({ posts: [{ id: 'b1', title: 'Kafka in practice', topic: 'kafka', status: 'ready', updated_at: '2026-11-01T00:00:00Z' }] }),
    'GET /api/notes': () => ({ notes: [{ id: 'n1', title: 'GraphRAG idea', status: 'open', updated_at: '2026-10-30T00:00:00Z' }] }),
    'POST /api/chat/share': () => ({ session_id: 's9', attachment: 'a1', duplicate: false }),
  });

describe('Composer attach from Kai (library picker)', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    act(() => useUi.setState({ toasts: [] }));
  });

  const openPicker = () => {
    fireEvent.click(screen.getByRole('button', { name: 'Attach' }));
    expect(screen.getByRole('menuitem', { name: /upload files/i })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('menuitem', { name: /from kai/i }));
  };

  it('lists research, courses, posts and notes, filters by search, and attaches the pick to this chat', async () => {
    const calls = library();
    const onShared = vi.fn();
    renderWithClient(<Harness sessionId="s1" onShared={onShared} />);
    openPicker();
    expect(await screen.findByRole('option', { name: 'Research: EV battery market' })).toBeInTheDocument();
    expect(await screen.findByRole('option', { name: 'Study course: Docker networking' })).toBeInTheDocument();
    expect(await screen.findByRole('option', { name: 'Blog post: Kafka in practice' })).toBeInTheDocument();
    expect(await screen.findByRole('option', { name: 'Note: GraphRAG idea' })).toBeInTheDocument();

    fireEvent.change(screen.getByRole('combobox', { name: /search your library/i }), { target: { value: 'docker' } });
    expect(screen.getAllByRole('option')).toHaveLength(1);
    fireEvent.keyDown(screen.getByRole('combobox', { name: /search your library/i }), { key: 'Enter' });

    await waitFor(() => expect(onShared).toHaveBeenCalledWith('s9'));
    expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ kind: 'study', ref: 'c1', session: 's1' });
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('kind filter narrows the list; with no chat yet the share creates one', async () => {
    const calls = library();
    const onShared = vi.fn();
    renderWithClient(<Harness sessionId={null} onShared={onShared} />);
    openPicker();
    await screen.findByRole('option', { name: 'Note: GraphRAG idea' });
    fireEvent.click(screen.getByRole('button', { name: 'Blog posts' }));
    expect(screen.getAllByRole('option').map((o) => o.getAttribute('aria-label'))).toEqual(['Blog post: Kafka in practice']);
    fireEvent.click(screen.getByRole('option', { name: 'Blog post: Kafka in practice' }).querySelector('button')!);
    await waitFor(() => expect(onShared).toHaveBeenCalledWith('s9'));
    expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ kind: 'blog', ref: 'b1' });
  });

  it('Escape closes the attach menu', () => {
    render(<Harness />);
    fireEvent.click(screen.getByRole('button', { name: 'Attach' }));
    fireEvent.keyDown(screen.getByRole('menuitem', { name: /from kai/i }), { key: 'Escape' });
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it('shared items render as kind chips with a clean title; uploaded files keep the file chip', () => {
    const at = (id: string, name: string): Attachment => ({ id, name, size: 2048, pages: null, chunks: 1, created: '' });
    render(<Harness files={[at('a1', 'Research - EV battery market.md'), at('a2', 'Note - GraphRAG idea.md'), at('a3', 'report.pdf')]} />);
    const chips = screen.getByRole('list', { name: 'Attached files' }).querySelectorAll('li');
    expect([...chips].map((c) => c.getAttribute('data-kind'))).toEqual(['research', 'note', 'file']);
    expect(chips[0]).toHaveTextContent('ResearchEV battery market');
    expect(chips[0]).not.toHaveTextContent('.md');
    expect(chips[2]).toHaveTextContent('report.pdf');
  });

  it('footer cannot clip Send: the button never shrinks and the hint only shows when the container is wide', () => {
    render(<Harness initial="hello" />);
    const send = screen.getByRole('button', { name: 'Send' });
    expect(send.className).toContain('shrink-0');
    expect(send.className).toContain('whitespace-nowrap');
    const hint = screen.getByTestId('composer-hint');
    expect(hint.className).toContain('hidden');
    expect(hint.className).toContain('@lg:inline-block');
    expect(hint.className).toContain('truncate');
    expect(screen.getByTestId('composer-footer').firstElementChild?.className).toContain('shrink-0');
  });
});

describe('Composer @ tagging (PG-02)', () => {
  const targets = [
    { kind: 'agent' as const, name: 'reviewer', description: 'reviews work' },
    { kind: 'skill' as const, name: 'cite-sources', description: 'cites facts' },
  ];
  function TagHarness({ onSubmit = vi.fn(), startTag = null }: { onSubmit?: (t: string) => void; startTag?: { kind: 'agent' | 'skill'; name: string } | null }) {
    const [text, setText] = useState('');
    const [tag, setTag] = useState(startTag);
    return (
      <Composer text={text} onText={setText} onSubmit={onSubmit} streaming={false} onStop={vi.fn()} rec="idle" onMic={vi.fn()} placeholder="Message"
        files={[]} uploads={[]} onFiles={vi.fn()} onRemoveFile={vi.fn()} speak={false} onSpeak={vi.fn()} tag={tag} onTag={setTag} targets={targets} />
    );
  }

  it('typing @ lists agents and skills, choosing one makes a chip and removes the @word', () => {
    render(<TagHarness />);
    const ta = screen.getByLabelText('Message') as HTMLTextAreaElement;
    fireEvent.change(ta, { target: { value: 'ask @rev' } });
    expect(screen.getByRole('listbox', { name: 'Agents and skills' })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: 'skill cite-sources' })).toBeNull();
    fireEvent.click(screen.getByRole('option', { name: 'agent reviewer' }));
    expect(screen.getByLabelText('Tagged')).toHaveTextContent('reviewer');
    expect(ta.value).toBe('ask ');
    expect(ta.placeholder).toContain('reviewer');
  });

  it('keyboard: arrows and Enter choose without sending; the x removes the tag; an email address is not a trigger', () => {
    const onSubmit = vi.fn();
    render(<TagHarness onSubmit={onSubmit} />);
    const ta = screen.getByLabelText('Message');
    fireEvent.change(ta, { target: { value: '@' } });
    fireEvent.keyDown(ta, { key: 'ArrowDown' });
    fireEvent.keyDown(ta, { key: 'Enter' });
    expect(onSubmit).not.toHaveBeenCalled();
    expect(screen.getByLabelText('Tagged')).toHaveTextContent('cite-sources');
    fireEvent.click(screen.getByRole('button', { name: 'Remove tag cite-sources' }));
    expect(screen.queryByLabelText('Tagged')).toBeNull();
    fireEvent.change(ta, { target: { value: 'mail me@example.com' } });
    expect(screen.queryByRole('listbox', { name: 'Agents and skills' })).toBeNull();
  });

  it('without the new props nothing changes: @ is plain text', () => {
    render(<Harness />);
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: '@rev' } });
    expect(screen.queryByRole('listbox', { name: 'Agents and skills' })).toBeNull();
  });
});
