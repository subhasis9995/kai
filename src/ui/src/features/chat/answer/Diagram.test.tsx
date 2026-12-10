import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { getSvgDimensions } from '@/components/diagram/DiagramViewerModal';

const mermaid = { initialize: vi.fn(), render: vi.fn() };
vi.mock('mermaid', () => ({ default: mermaid }));

describe('Diagram', () => {
  it('draws the diagram, labels it for screen readers and shows its caption', async () => {
    mermaid.render.mockResolvedValueOnce({ svg: '<svg data-x="1" viewBox="0 0 800 400"></svg>' });
    const { Diagram } = await import('./Diagram');
    const { container } = render(<Diagram source={'flowchart LR\n A-->B'} alt="A to B" caption="How A reaches B" />);
    await waitFor(() => expect(container.querySelector('svg[data-x="1"]')).not.toBeNull());
    expect(screen.getByRole('img', { name: 'A to B' })).toBeInTheDocument();
    expect(screen.getByText('How A reaches B')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /enlarge diagram/i })).toBeInTheDocument();
    expect(mermaid.initialize).toHaveBeenCalledWith(expect.objectContaining({ securityLevel: 'strict' }));
  });

  it('shows the source as code when it cannot be drawn, never an error box', async () => {
    mermaid.render.mockRejectedValueOnce(new Error('Parse error'));
    const { Diagram } = await import('./Diagram');
    render(<Diagram source={'flowchart LR\n A-->'} />);
    expect(await screen.findByTestId('diagram-fallback')).toHaveTextContent('flowchart LR');
    expect(screen.queryByText(/parse error/i)).toBeNull();
  });

  it('opens interactive viewer modal with zoom, pan, and code controls when enlarged', async () => {
    const user = userEvent.setup();
    mermaid.render.mockResolvedValueOnce({ svg: '<svg data-x="2" viewBox="0 0 1000 500"></svg>' });
    const { Diagram } = await import('./Diagram');
    render(<Diagram source={'flowchart LR\n NodeA-->NodeB'} alt="Architecture Diagram" caption="System Architecture" />);
    
    // Click enlarge button
    const enlargeBtn = await screen.findByRole('button', { name: /enlarge diagram/i });
    await user.click(enlargeBtn);

    // Modal dialog is open
    expect(await screen.findByRole('region', { name: /diagram canvas/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /zoom in/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /zoom out/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /fit to screen/i })).toBeInTheDocument();

    // Zoom in increases zoom level
    const zoomInBtn = screen.getByRole('button', { name: /zoom in/i });
    await user.click(zoomInBtn);

    // Toggle Mermaid source drawer
    const codeBtn = screen.getByRole('button', { name: /toggle mermaid source/i });
    await user.click(codeBtn);
    expect(screen.getByText(/NodeA-->NodeB/)).toBeInTheDocument();

    // Close dialog
    const closeBtn = screen.getByRole('button', { name: /close/i });
    await user.click(closeBtn);
  });

  it('extracts dimensions correctly from viewBox and width/height', () => {
    expect(getSvgDimensions('<svg viewBox="0 0 1200 600"></svg>')).toEqual({ width: 1200, height: 600 });
    expect(getSvgDimensions('<svg width="850px" height="420px"></svg>')).toEqual({ width: 850, height: 420 });
    expect(getSvgDimensions('<svg></svg>')).toEqual({ width: 900, height: 500 });
  });
});
