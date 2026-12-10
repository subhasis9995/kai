import { render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { CodeView } from './CodeView';

describe('CodeView', () => {
  it('highlights python by file name', async () => {
    const { container } = render(<CodeView code={'def f():\n    return 1\n'} filename="sum_app.py" />);
    await waitFor(() => expect(container.querySelector('.hljs-keyword')).not.toBeNull());
    expect(screen.getByRole('region', { name: /sum_app.py/ })).toHaveAttribute('data-lang', 'python');
  });

  it('renders unknown types plain and escapes markup', () => {
    const { container } = render(<CodeView code={'<script>alert(1)</script>'} filename="notes.xyz" />);
    expect(container.querySelector('script')).toBeNull();
    expect(container.querySelector('code')?.textContent).toBe('<script>alert(1)</script>');
  });

  it('caps long files with a note and a link to the whole file', () => {
    const code = Array.from({ length: 30 }, (_, i) => `x = ${i}`).join('\n');
    render(<CodeView code={code} filename="big.py" maxLines={10} rawHref="/raw" />);
    expect(screen.getByRole('note')).toHaveTextContent('Showing first 10 of 30 lines');
    expect(screen.getByRole('link', { name: /whole file/ })).toHaveAttribute('href', '/raw');
  });
});
