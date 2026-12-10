import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { SvgDiagram } from './SvgDiagram';

const base = {
  svg: '<svg data-x="1" viewBox="0 0 200 80"></svg>',
  nodes: [{ id: 'a', label: 'Web' }, { id: 'b', label: 'API' }],
  edges: [{ from: 'a', to: 'b', label: 'https' }],
};

describe('SvgDiagram', () => {
  it('shows the drawn svg with an accessible name and caption', () => {
    const { container } = render(<SvgDiagram {...base} alt="Web calls API" caption="Request path" />);
    expect(container.querySelector('svg[data-x="1"]')).not.toBeNull();
    expect(screen.getByRole('img', { name: 'Web calls API' })).toBeInTheDocument();
    expect(screen.getByText('Request path')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /enlarge diagram/i })).toBeInTheDocument();
  });
});
