import { ChevronLeft, ChevronRight, ZoomIn, ZoomOut } from 'lucide-react';
import { useState } from 'react';
import { fileUrl, pageUrl, type PdfInfo } from '@/api/docHooks';
import { Button } from '@/components/ui/button';

export const ZOOMS = [1, 1.5, 2, 3];

/** Field box from PDF points (origin bottom-left) to CSS pixels over a page rendered at `scale`. */
export function fieldBox(rect: number[], pageH: number, scale: number) {
  const [x0, y0, x1, y1] = rect as [number, number, number, number];
  return { left: x0 * scale, top: (pageH - y1) * scale, width: (x1 - x0) * scale, height: (y1 - y0) * scale };
}

/** Server-rendered pages (no script runs from the document) with paging, zoom and field highlights. */
export function PdfViewer({ id, name, info }: { id: string; name: string; info?: PdfInfo }) {
  const [page, setPage] = useState(0);
  const [zi, setZi] = useState(1);
  const [failed, setFailed] = useState(false);
  const scale = ZOOMS[zi]!;
  const pages = info?.pages ?? 1;
  const size = info?.page_sizes[page];
  const boxes = (info?.fields ?? []).flatMap((f) => (f.rects ?? []).filter(() => f.page === page).map((r, i) => ({ f, r, i })));
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <Button size="icon" aria-label="Previous page" disabled={page <= 0} onClick={() => { setPage(page - 1); setFailed(false); }}>
          <ChevronLeft size={16} />
        </Button>
        <span className="text-sm" aria-live="polite">
          Page {page + 1} of {pages}
        </span>
        <Button size="icon" aria-label="Next page" disabled={page + 1 >= pages} onClick={() => { setPage(page + 1); setFailed(false); }}>
          <ChevronRight size={16} />
        </Button>
        <Button size="icon" aria-label="Zoom out" disabled={zi === 0} onClick={() => setZi(zi - 1)}>
          <ZoomOut size={16} />
        </Button>
        <Button size="icon" aria-label="Zoom in" disabled={zi === ZOOMS.length - 1} onClick={() => setZi(zi + 1)}>
          <ZoomIn size={16} />
        </Button>
        <a className="ml-auto text-xs underline" href={fileUrl(id)} download>
          Download {name}
        </a>
      </div>
      <div className="max-h-[70vh] overflow-auto rounded-xl border border-line bg-fg/5 p-2">
        {failed ? (
          <div className="p-6 text-center text-sm text-muted">This page could not be shown.</div>
        ) : (
          <div className="relative inline-block" style={{ minWidth: size ? size[0]! * scale : undefined }}>
            <img alt={`${name}, page ${page + 1}`} src={pageUrl(id, page, scale)} onError={() => setFailed(true)} className="block max-w-none bg-white" draggable={false} />
            {size &&
              boxes.map(({ f, r, i }) => (
                <div
                  key={`${f.name}-${i}`}
                  title={f.name}
                  data-field={f.name}
                  className="pointer-events-none absolute rounded-sm border border-accent bg-accent/10"
                  style={fieldBox(r, size[1]!, scale)}
                />
              ))}
          </div>
        )}
      </div>
    </div>
  );
}
