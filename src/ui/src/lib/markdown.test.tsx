import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { Markdown } from './markdown';

vi.mock('mermaid', () => ({
  default: {
    initialize: vi.fn(),
    render: vi.fn(async () => ({ svg: '<svg data-testid="svg-mock"></svg>' })),
  },
}));

describe('Markdown', () => {

  it('renders bold, lists and tables', () => {
    render(<Markdown>{'**bold** text\n\n- one\n- two\n\n| a | b |\n|---|---|\n| 1 | 2 |'}</Markdown>);
    expect(screen.getByText('bold').tagName).toBe('STRONG');
    expect(screen.getAllByRole('listitem')).toHaveLength(2);
    expect(screen.getByRole('table')).toBeInTheDocument();
  });

  it('never renders raw HTML or scripts', () => {
    const { container } = render(<Markdown>{'<script>alert(1)</script><img src=x onerror=alert(1)> hi'}</Markdown>);
    expect(container.querySelector('script')).toBeNull();
    expect(container.querySelector('img')).toBeNull();
  });

  it('opens http(s) links in a new tab safely and drops javascript: links', () => {
    render(<Markdown>{'[ok](https://example.com) and [bad](javascript:alert(1))'}</Markdown>);
    const ok = screen.getByRole('link', { name: 'ok' });
    expect(ok).toHaveAttribute('target', '_blank');
    expect(ok).toHaveAttribute('rel', expect.stringContaining('noopener'));
    expect(screen.queryByRole('link', { name: 'bad' })).toBeNull();
  });

  it('renders mermaid code blocks using the Diagram component', async () => {
    render(<Markdown>{'```mermaid\nflowchart LR\nA-->B\n```'}</Markdown>);
    expect(await screen.findByTestId('diagram')).toBeInTheDocument();
  });
});


