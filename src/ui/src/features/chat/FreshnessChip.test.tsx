import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { FreshnessChip } from './MessageBubble';

const meta = (freshness: Record<string, unknown>) => ({ freshness }) as never;

describe('FreshnessChip', () => {
  it('shows the source host and the fetch time for a fresh live answer', () => {
    render(<FreshnessChip meta={meta({ need: 'live', status: 'fresh', source: 'https://www.finance.example/quote/HDFCBANK.NS', as_of: '2026-10-07 15:29 IST' })} />);
    expect(screen.getByText(/fresh · finance\.example · 15:29 IST/)).toBeInTheDocument();
  });

  it('says unverified when nothing could be fetched', () => {
    render(<FreshnessChip meta={meta({ need: 'live', status: 'unfetched' })} />);
    expect(screen.getByText('unverified')).toBeInTheDocument();
  });

  it('renders nothing for stable answers or messages without freshness', () => {
    const { container, rerender } = render(<FreshnessChip meta={meta({ need: 'stable' })} />);
    expect(container).toBeEmptyDOMElement();
    rerender(<FreshnessChip meta={{ tier: 'local' } as never} />);
    expect(container).toBeEmptyDOMElement();
  });
});
