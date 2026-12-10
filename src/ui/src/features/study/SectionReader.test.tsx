import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import type { AnchorHTMLAttributes, ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { SectionReader } from './SectionReader';
import { course, lesson, row } from './fixtures';
import { mockFetch, renderWithClient } from '@/test/utils';

vi.mock('@tanstack/react-router', async (orig) => ({
  ...(await orig<Record<string, unknown>>()),
  Link: ({ to, children, params: _p, search: _s, ...props }: { to: string; children: ReactNode; params?: unknown; search?: unknown } & AnchorHTMLAttributes<HTMLAnchorElement>) => <a href={to} {...props}>{children}</a>,
}));
vi.mock('mermaid', () => ({ default: { initialize: vi.fn(), render: vi.fn(async () => ({ svg: '<svg></svg>' })) } }));
beforeEach(() => localStorage.clear());
afterEach(() => vi.unstubAllGlobals());

const props = (over: Partial<Parameters<typeof SectionReader>[0]> = {}) => ({
  course: course(), row: row(), lesson: lesson(), loading: false, startIdx: 0, onIndex: vi.fn(), onFinish: vi.fn(), nextTitle: 'Bridge networks', onAsk: vi.fn(), onSection: vi.fn(), ...over,
});

describe('SectionReader', () => {
  it('opens on one page (slides) by default, with a banner and page progress', () => {
    mockFetch({});
    renderWithClient(<SectionReader {...props()} />);
    expect(screen.getByRole('heading', { name: 'Why it matters' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'The core idea' })).toBeNull();
    expect(screen.getByTestId('lesson-banner')).toBeInTheDocument();
    expect(screen.getAllByText(/Page 1 of 3/i).length).toBeGreaterThan(0);
  });

  it('shows one section at a time with a progress bar, steps with Next and Previous, and reports where the reader is', () => {
    mockFetch({});
    localStorage.setItem('kai.study.mode', 'slides');
    const p = props();
    renderWithClient(<SectionReader {...p} />);
    expect(screen.getByRole('heading', { name: 'What is a container network' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Why it matters' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'The core idea' })).toBeNull();
    expect(screen.getByRole('button', { name: /previous/i })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: /next/i }));
    expect(screen.getByRole('heading', { name: 'The core idea' })).toBeInTheDocument();
    expect(p.onIndex).toHaveBeenLastCalledWith(1);
    expect(p.onSection).toHaveBeenLastCalledWith('core');
    fireEvent.click(screen.getByRole('button', { name: /previous/i }));
    expect(screen.getByRole('heading', { name: 'Why it matters' })).toBeInTheDocument();
  });

  it('the arrow keys move between sections, and the section bar jumps', () => {
    mockFetch({});
    localStorage.setItem('kai.study.mode', 'slides');
    renderWithClient(<SectionReader {...props()} />);
    fireEvent.keyDown(window, { key: 'ArrowRight' });
    expect(screen.getByRole('heading', { name: 'The core idea' })).toBeInTheDocument();
    fireEvent.keyDown(window, { key: 'ArrowLeft' });
    expect(screen.getByRole('heading', { name: 'Why it matters' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /section 3: try it/i }));
    expect(screen.getByRole('heading', { name: 'Try it' })).toBeInTheDocument();
  });

  it('starts where the learner left off and finishes with Finish and next lesson, plus a quiz link', () => {
    mockFetch({});
    localStorage.setItem('kai.study.mode', 'slides');
    const p = props({ startIdx: 2 });
    renderWithClient(<SectionReader {...p} />);
    expect(screen.getByRole('heading', { name: 'Try it' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /quiz me on this/i })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /finish and go to the next lesson/i }));
    expect(p.onFinish).toHaveBeenCalled();
  });

  it('the exercise keeps its hint and solution hidden until asked', () => {
    mockFetch({});
    localStorage.setItem('kai.study.mode', 'scroll');
    renderWithClient(<SectionReader {...props({ startIdx: 2 })} />);
    expect(screen.queryByText('docker network ls')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /show hint/i }));
    expect(screen.getByText('docker network ls')).toBeInTheDocument();
    expect(screen.queryByText('Run docker network ls.')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /show solution/i }));
    expect(screen.getByText('Run docker network ls.')).toBeInTheDocument();
  });

  it('scroll mode shows every section on one page and remembers the choice', () => {
    mockFetch({});
    localStorage.setItem('kai.study.mode', 'slides');
    renderWithClient(<SectionReader {...props()} />);
    fireEvent.click(screen.getByRole('button', { name: /scroll/i }));
    for (const h of ['Why it matters', 'The core idea', 'Try it']) expect(screen.getByRole('heading', { name: h })).toBeInTheDocument();
    expect(localStorage.getItem('kai.study.mode')).toBe('scroll');
  });

  it('citation markers link to the course sources', () => {
    mockFetch({});
    renderWithClient(<SectionReader {...props()} />);
    const cite = screen.getByRole('link', { name: /source 1: docker networking overview/i });
    expect(cite).toHaveAttribute('href', 'https://docs.example.com/networking');
  });

  it('a saved simpler version and example can be switched on, and the original comes back', () => {
    mockFetch({});
    const l = lesson({ variants: { why: { simple: [{ type: 'markdown', text: 'Simple words here.' }], example: [{ type: 'markdown', text: 'One more example.' }] } } });
    renderWithClient(<SectionReader {...props({ lesson: l })} />);
    fireEvent.click(screen.getByRole('button', { name: 'Simpler' }));
    expect(screen.getByText('Simple words here.')).toBeInTheDocument();
    expect(screen.queryByText(/containers need roads/i)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Another example' }));
    expect(screen.getByText('One more example.')).toBeInTheDocument();
    expect(screen.getByText(/containers need roads/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Original' }));
    expect(screen.queryByText('One more example.')).toBeNull();
  });

  it('a lesson still being written says so, and a failed one can be tried again', async () => {
    const calls = mockFetch({ 'POST /api/study/courses/c1/lessons/l1/retry': () => ({}) });
    const { rerender: plain, client } = renderWithClient(<SectionReader {...props({ row: row({ status: 'writing' }), lesson: undefined })} />);
    const rerender = (ui: React.ReactElement) => plain(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
    expect(screen.getByText('Writing this lesson now…')).toBeInTheDocument();
    rerender(<SectionReader {...props({ row: row({ status: 'todo' }), lesson: undefined })} />);
    expect(screen.getByText('This lesson is next in line.')).toBeInTheDocument();
    rerender(<SectionReader {...props({ row: row({ status: 'failed', error: 'The model did not return a usable lesson.' }), lesson: undefined })} />);
    expect(screen.getByRole('alert')).toHaveTextContent('usable lesson');
    fireEvent.click(screen.getByRole('button', { name: /try again/i }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith('/l1/retry'))).toBe(true));
  });

  it('a medical, legal or financial course carries a standing notice', () => {
    mockFetch({});
    renderWithClient(<SectionReader {...props({ course: course({ flags: { care: 'medical' } }) })} />);
    expect(screen.getByTestId('care-note')).toHaveTextContent('not medical advice');
  });

  it('an ordinary course has no notice, and a picture shows where it came from', () => {
    mockFetch({});
    const l = lesson({ sections: [{ id: 'a', title: 'A picture', blocks: [{ type: 'image', src: '/api/study/assets/a1', alt: 'A bridge', caption: 'Bridge', credit: 'Generated illustration' }] }] });
    renderWithClient(<SectionReader {...props({ lesson: l })} />);
    expect(screen.queryByTestId('care-note')).toBeNull();
    expect(screen.getByAltText('A bridge')).toHaveAttribute('src', '/api/study/assets/a1');
    expect(screen.getByText('Generated illustration')).toBeInTheDocument();
  });
});
