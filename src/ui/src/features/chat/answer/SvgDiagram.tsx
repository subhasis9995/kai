import { Maximize2 } from 'lucide-react';
import { useState } from 'react';
import { DiagramViewerModal } from '@/components/diagram/DiagramViewerModal';

export interface SvgDiagramData {
  svg: string;
  nodes: { id: string; label: string; sub?: string }[];
  edges: { from: string; to: string; label?: string }[];
  alt?: string | undefined;
  caption?: string | undefined;
}

/** A diagram the server drew from nodes and edges (`diagram_svg.py`). The SVG is built from a fixed tag set with escaped text, so it is
 * safe to inline; it uses the app's own colour variables and follows light/dark. */
export function SvgDiagram({ svg, nodes, edges, alt, caption }: SvgDiagramData) {
  const [big, setBig] = useState(false);
  const name = (id: string) => nodes.find((n) => n.id === id)?.label ?? id;
  const text = edges.map((e) => `${name(e.from)} -> ${name(e.to)}${e.label ? ` (${e.label})` : ''}`).join('\n') || nodes.map((n) => n.label).join('\n');
  return (
    <figure data-testid="svgdiagram" className="group relative my-3">
      <div
        role="img"
        aria-label={alt || 'Diagram'}
        onClick={() => setBig(true)}
        className="relative flex cursor-pointer items-center justify-center overflow-x-auto rounded-xl border border-line bg-panel p-4 hover:border-accent/50 [&_svg]:h-auto [&_svg]:max-w-full [&_svg]:select-none"
        dangerouslySetInnerHTML={{ __html: svg }}
      />
      <button
        type="button"
        onClick={() => setBig(true)}
        aria-label="Enlarge diagram"
        className="absolute right-3 top-3 flex h-7 items-center gap-1.5 rounded-lg border border-line bg-panel/90 px-2.5 text-xs font-medium text-muted hover:border-accent hover:text-fg sm:opacity-0 sm:group-hover:opacity-100"
      >
        <Maximize2 size={13} />
        <span className="hidden sm:inline">Zoom</span>
      </button>
      {caption && <figcaption className="mt-1.5 text-xs text-muted">{caption}</figcaption>}
      <DiagramViewerModal open={big} onOpenChange={setBig} svg={svg} source={text} title={alt || 'Diagram'} caption={caption} />
    </figure>
  );
}
