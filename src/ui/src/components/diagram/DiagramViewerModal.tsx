import * as RDialog from '@radix-ui/react-dialog';
import {
  Check,
  Code2,
  Copy,
  Download,
  Expand,
  Network,
  RotateCcw,
  Shrink,
  X,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { cn } from '@/lib/cn';

export function getSvgDimensions(svgString: string): { width: number; height: number } {
  const vbMatch = /viewBox\s*=\s*["']\s*([-\d.]+)[,\s]+([-\d.]+)[,\s]+([-\d.]+)[,\s]+([-\d.]+)\s*["']/i.exec(svgString);
  if (vbMatch && vbMatch[3] && vbMatch[4]) {
    const w = parseFloat(vbMatch[3]);
    const h = parseFloat(vbMatch[4]);
    if (!Number.isNaN(w) && !Number.isNaN(h) && w > 0 && h > 0) return { width: w, height: h };
  }
  const wMatch = /\bwidth\s*=\s*["']\s*([\d.]+)(?:px)?\s*["']/i.exec(svgString);
  const hMatch = /\bheight\s*=\s*["']\s*([\d.]+)(?:px)?\s*["']/i.exec(svgString);
  if (wMatch && hMatch && wMatch[1] && hMatch[1]) {
    const w = parseFloat(wMatch[1]);
    const h = parseFloat(hMatch[1]);
    if (!Number.isNaN(w) && !Number.isNaN(h) && w > 0 && h > 0) return { width: w, height: h };
  }
  return { width: 900, height: 500 };
}


interface DiagramViewerModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  svg: string;
  source: string;
  title?: string;
  caption?: string;
}

export function DiagramViewerModal({
  open,
  onOpenChange,
  svg,
  source,
  title = 'Diagram',
  caption,
}: DiagramViewerModalProps) {
  const [scale, setScale] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [showCode, setShowCode] = useState(false);
  const [copiedSvg, setCopiedSvg] = useState(false);
  const [copiedCode, setCopiedCode] = useState(false);
  const [isDragging, setIsDragging] = useState(false);

  const viewportRef = useRef<HTMLDivElement>(null);
  const dragRef = useRef<{
    isDragging: boolean;
    startX: number;
    startY: number;
    origPanX: number;
    origPanY: number;
  }>({ isDragging: false, startX: 0, startY: 0, origPanX: 0, origPanY: 0 });

  const activePointers = useRef<Map<number, { x: number; y: number }>>(new Map());
  const pinchRef = useRef<{ initialDistance: number; initialScale: number } | null>(null);

  const dims = getSvgDimensions(svg);

  // Fit diagram neatly within viewport with padding
  const fitToScreen = useCallback(() => {
    if (!viewportRef.current) return;
    const rect = viewportRef.current.getBoundingClientRect();
    const vw = rect.width;
    const vh = rect.height;
    if (vw <= 0 || vh <= 0) return;

    const pad = 48;
    const availW = Math.max(80, vw - pad * 2);
    const availH = Math.max(80, vh - pad * 2);

    const fitScale = Math.min(availW / dims.width, availH / dims.height);
    // Limit fitScale so very small diagrams don't blow up uncontrollably
    const targetScale = Math.min(Math.max(0.15, fitScale), 1.25);

    const targetPanX = (vw - dims.width * targetScale) / 2;
    const targetPanY = (vh - dims.height * targetScale) / 2;

    setScale(targetScale);
    setPan({ x: targetPanX, y: targetPanY });
  }, [dims.width, dims.height]);

  // Actual 1:1 scale centered
  const actualSize = useCallback(() => {
    if (!viewportRef.current) return;
    const rect = viewportRef.current.getBoundingClientRect();
    const vw = rect.width;
    const vh = rect.height;
    setScale(1);
    setPan({
      x: (vw - dims.width) / 2,
      y: (vh - dims.height) / 2,
    });
  }, [dims.width, dims.height]);

  // Reset/fit upon opening
  useEffect(() => {
    if (open) {
      // Small timeout to ensure DOM rect is measured after modal portal mounts
      const timer = setTimeout(() => {
        fitToScreen();
      }, 50);
      return () => clearTimeout(timer);
    }
  }, [open, fitToScreen]);

  // Refit when fullscreen toggles or window resizes
  useEffect(() => {
    if (!open) return;
    const handleResize = () => fitToScreen();
    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, [open, fitToScreen, isFullscreen]);

  // Smooth zoom around a focal point (e.g. cursor or center of viewport)
  const zoomAtPoint = useCallback(
    (factor: number, clientX?: number, clientY?: number) => {
      if (!viewportRef.current) return;
      const rect = viewportRef.current.getBoundingClientRect();
      const focalX = clientX !== undefined ? clientX - rect.left : rect.width / 2;
      const focalY = clientY !== undefined ? clientY - rect.top : rect.height / 2;

      setScale((prevScale) => {
        const newScale = Math.min(6, Math.max(0.15, prevScale * factor));
        if (newScale === prevScale) return prevScale;

        setPan((prevPan) => ({
          x: focalX - (focalX - prevPan.x) * (newScale / prevScale),
          y: focalY - (focalY - prevPan.y) * (newScale / prevScale),
        }));

        return newScale;
      });
    },
    [],
  );

  const zoomIn = useCallback(() => zoomAtPoint(1.25), [zoomAtPoint]);
  const zoomOut = useCallback(() => zoomAtPoint(0.8), [zoomAtPoint]);

  // Wheel zoom with focal point
  const handleWheel = (e: React.WheelEvent) => {
    e.preventDefault();
    const factor = e.deltaY < 0 ? 1.15 : 0.87;
    zoomAtPoint(factor, e.clientX, e.clientY);
  };

  // Pointer drag and touch pinch handling
  const handlePointerDown = (e: React.PointerEvent) => {
    activePointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });

    if (activePointers.current.size === 1) {
      if (e.button !== 0) return;
      dragRef.current = {
        isDragging: true,
        startX: e.clientX,
        startY: e.clientY,
        origPanX: pan.x,
        origPanY: pan.y,
      };
      setIsDragging(true);
      (e.target as HTMLElement).setPointerCapture?.(e.pointerId);
    } else if (activePointers.current.size === 2) {
      // Touch pinch start
      dragRef.current.isDragging = false;
      setIsDragging(false);
      const points = Array.from(activePointers.current.values());
      const p0 = points[0];
      const p1 = points[1];
      if (p0 && p1) {
        const dist = Math.hypot(p0.x - p1.x, p0.y - p1.y);
        pinchRef.current = { initialDistance: dist, initialScale: scale };
      }
    }
  };

  const handlePointerMove = (e: React.PointerEvent) => {
    if (activePointers.current.has(e.pointerId)) {
      activePointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    }

    if (activePointers.current.size === 2 && pinchRef.current) {
      const points = Array.from(activePointers.current.values());
      const p0 = points[0];
      const p1 = points[1];
      if (p0 && p1 && pinchRef.current.initialDistance > 0) {
        const dist = Math.hypot(p0.x - p1.x, p0.y - p1.y);
        const factor = dist / pinchRef.current.initialDistance;
        const newScale = Math.min(6, Math.max(0.15, pinchRef.current.initialScale * factor));
        const midX = (p0.x + p1.x) / 2;
        const midY = (p0.y + p1.y) / 2;
        zoomAtPoint(newScale / scale, midX, midY);
      }
      return;
    }


    if (!dragRef.current.isDragging) return;
    const dx = e.clientX - dragRef.current.startX;
    const dy = e.clientY - dragRef.current.startY;
    setPan({
      x: dragRef.current.origPanX + dx,
      y: dragRef.current.origPanY + dy,
    });
  };

  const handlePointerUp = (e: React.PointerEvent) => {
    activePointers.current.delete(e.pointerId);
    if (activePointers.current.size < 2) {
      pinchRef.current = null;
    }
    if (activePointers.current.size === 0) {
      dragRef.current.isDragging = false;
      setIsDragging(false);
      try {
        (e.target as HTMLElement).releasePointerCapture?.(e.pointerId);
      } catch {
        // ignore
      }
    }
  };

  // Keyboard navigation
  useEffect(() => {
    if (!open) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return;

      if (e.key === '+' || e.key === '=') {
        e.preventDefault();
        zoomIn();
      } else if (e.key === '-' || e.key === '_') {
        e.preventDefault();
        zoomOut();
      } else if (e.key === '0') {
        e.preventDefault();
        fitToScreen();
      } else if (e.key === '1') {
        e.preventDefault();
        actualSize();
      } else if (e.key.toLowerCase() === 'f') {
        e.preventDefault();
        setIsFullscreen((f) => !f);
      } else if (e.key.toLowerCase() === 'c') {
        e.preventDefault();
        setShowCode((c) => !c);
      } else if (e.key === 'ArrowLeft') {
        e.preventDefault();
        setPan((p) => ({ ...p, x: p.x + 50 }));
      } else if (e.key === 'ArrowRight') {
        e.preventDefault();
        setPan((p) => ({ ...p, x: p.x - 50 }));
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        setPan((p) => ({ ...p, y: p.y + 50 }));
      } else if (e.key === 'ArrowDown') {
        e.preventDefault();
        setPan((p) => ({ ...p, y: p.y - 50 }));
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [open, fitToScreen, actualSize, zoomIn, zoomOut]);

  // Download SVG file
  const handleDownloadSvg = () => {
    try {
      const blob = new Blob([svg], { type: 'image/svg+xml;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      const safeTitle = (title || 'diagram').toLowerCase().replace(/[^a-z0-9_-]/g, '_');
      a.download = `${safeTitle}.svg`;
      a.href = url;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
    } catch {
      // ignore
    }
  };

  // Copy SVG string
  const handleCopySvg = async () => {
    try {
      await navigator.clipboard.writeText(svg);
      setCopiedSvg(true);
      setTimeout(() => setCopiedSvg(false), 1500);
    } catch {
      // ignore
    }
  };

  // Copy Mermaid source code
  const handleCopyCode = async () => {
    try {
      await navigator.clipboard.writeText(source);
      setCopiedCode(true);
      setTimeout(() => setCopiedCode(false), 1500);
    } catch {
      // ignore
    }
  };

  const zoomPercent = Math.round(scale * 100);

  return (
    <RDialog.Root open={open} onOpenChange={onOpenChange}>
      <RDialog.Portal>
        {/* Modern backdrop */}
        <RDialog.Overlay className="fixed inset-0 z-[100] bg-black/80 backdrop-blur-md transition-opacity" />

        {/* Modal container: near fullscreen or full window */}
        <RDialog.Content
          aria-label={title || 'Interactive Diagram Viewer'}
          className={cn(
            'fixed z-[101] flex flex-col overflow-hidden bg-panel text-fg shadow-2xl transition-all duration-150 outline-none select-none',
            isFullscreen
              ? 'inset-0 rounded-none border-0'
              : 'inset-3 sm:inset-5 md:inset-8 lg:inset-10 rounded-2xl border border-line',
          )}
        >
          {/* Accessible hidden dialog title & description for Radix */}
          <RDialog.Title className="sr-only">{title || 'Interactive Diagram Viewer'}</RDialog.Title>
          <RDialog.Description className="sr-only">
            {caption || 'Zoomable and pannable diagram view'}
          </RDialog.Description>

          {/* Header Bar */}
          <header className="flex h-14 shrink-0 items-center justify-between border-b border-line px-4 sm:px-6 bg-panel/90 backdrop-blur-md">
            {/* Title & info */}
            <div className="flex min-w-0 items-center gap-2.5">
              <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-accent/10 text-accent">
                <Network size={17} />
              </div>
              <div className="min-w-0">
                <h2 className="truncate text-sm font-semibold text-fg" title={title}>
                  {title}
                </h2>
                {caption && (
                  <p className="hidden truncate text-xs text-muted sm:block" title={caption}>
                    {caption}
                  </p>
                )}
              </div>
            </div>

            {/* Toolbar */}
            <div className="flex items-center gap-1 sm:gap-2">
              {/* Zoom cluster */}
              <div className="flex items-center rounded-lg border border-line bg-panel p-0.5 shadow-xs">
                <button
                  type="button"
                  onClick={zoomOut}
                  disabled={scale <= 0.15}
                  aria-label="Zoom out"
                  title="Zoom out (-)"
                  className="flex h-7 w-7 items-center justify-center rounded-md text-muted transition-colors hover:bg-fg/5 hover:text-fg disabled:opacity-40"
                >
                  <ZoomOut size={14} />
                </button>

                <button
                  type="button"
                  onClick={fitToScreen}
                  title="Click to fit to screen (0)"
                  className="min-w-11 px-1.5 py-0.5 text-center font-mono text-xs font-medium text-fg hover:text-accent"
                >
                  {zoomPercent}%
                </button>

                <button
                  type="button"
                  onClick={zoomIn}
                  disabled={scale >= 6}
                  aria-label="Zoom in"
                  title="Zoom in (+)"
                  className="flex h-7 w-7 items-center justify-center rounded-md text-muted transition-colors hover:bg-fg/5 hover:text-fg disabled:opacity-40"
                >
                  <ZoomIn size={14} />
                </button>
              </div>

              {/* View actions: Fit & 1:1 */}
              <div className="hidden items-center gap-1 sm:flex">
                <button
                  type="button"
                  onClick={fitToScreen}
                  aria-label="Fit to screen"
                  title="Fit to view (0)"
                  className="flex h-8 items-center gap-1 rounded-lg border border-line px-2.5 text-xs font-medium text-muted transition-colors hover:border-accent/40 hover:text-fg"
                >
                  <RotateCcw size={13} />
                  <span>Fit</span>
                </button>

                <button
                  type="button"
                  onClick={actualSize}
                  aria-label="Actual size 100%"
                  title="Actual size 100% (1)"
                  className="flex h-8 items-center rounded-lg border border-line px-2 text-xs font-medium text-muted transition-colors hover:border-accent/40 hover:text-fg"
                >
                  1:1
                </button>
              </div>

              {/* Utilities: Code, Download, Copy, Fullscreen, Close */}
              <div className="flex items-center gap-1 border-l border-line pl-1 sm:pl-2">
                <button
                  type="button"
                  onClick={() => setShowCode(!showCode)}
                  aria-label="Toggle Mermaid source"
                  title="View Mermaid source code (C)"
                  className={cn(
                    'flex h-8 w-8 items-center justify-center rounded-lg border transition-colors',
                    showCode
                      ? 'border-accent bg-accent/10 text-accent'
                      : 'border-line text-muted hover:text-fg hover:border-line-subtle',
                  )}
                >
                  <Code2 size={15} />
                </button>

                <button
                  type="button"
                  onClick={handleCopySvg}
                  aria-label="Copy SVG markup"
                  title="Copy SVG markup to clipboard"
                  className="flex h-8 w-8 items-center justify-center rounded-lg border border-line text-muted transition-colors hover:text-fg"
                >
                  {copiedSvg ? <Check size={14} className="text-ok" /> : <Copy size={14} />}
                </button>

                <button
                  type="button"
                  onClick={handleDownloadSvg}
                  aria-label="Download SVG"
                  title="Download SVG file"
                  className="flex h-8 w-8 items-center justify-center rounded-lg border border-line text-muted transition-colors hover:text-fg"
                >
                  <Download size={14} />
                </button>

                <button
                  type="button"
                  onClick={() => setIsFullscreen(!isFullscreen)}
                  aria-label="Toggle fullscreen"
                  title={isFullscreen ? 'Exit fullscreen (F)' : 'Fullscreen (F)'}
                  className="hidden h-8 w-8 items-center justify-center rounded-lg border border-line text-muted transition-colors hover:text-fg sm:flex"
                >
                  {isFullscreen ? <Shrink size={14} /> : <Expand size={14} />}
                </button>

                <RDialog.Close
                  aria-label="Close"
                  className="flex h-8 w-8 cursor-pointer items-center justify-center rounded-lg border border-line text-muted transition-colors hover:border-bad/40 hover:bg-bad/10 hover:text-bad"
                >
                  <X size={16} />
                </RDialog.Close>
              </div>
            </div>
          </header>

          {/* Main Content Area */}
          <div className="relative flex flex-1 overflow-hidden">
            {/* Interactive Canvas */}
            <div
              ref={viewportRef}
              onWheel={handleWheel}
              onPointerDown={handlePointerDown}
              onPointerMove={handlePointerMove}
              onPointerUp={handlePointerUp}
              onPointerCancel={handlePointerUp}
              onDoubleClick={fitToScreen}
              role="region"
              aria-label="Diagram Canvas"
              className={cn(
                'relative flex-1 w-full h-full overflow-hidden touch-none select-none',
                isDragging ? 'cursor-grabbing' : 'cursor-grab',
              )}
              style={{
                backgroundImage:
                  'radial-gradient(circle, var(--color-line) 1.2px, transparent 1.2px)',
                backgroundSize: '24px 24px',
              }}
            >
              {/* Scaled & Panned Content Wrapper */}
              <div
                style={{
                  position: 'absolute',
                  left: 0,
                  top: 0,
                  width: `${dims.width}px`,
                  height: `${dims.height}px`,
                  transform: `translate3d(${pan.x}px, ${pan.y}px, 0) scale(${scale})`,
                  transformOrigin: '0 0',
                  transition: isDragging ? 'none' : 'transform 100ms cubic-bezier(0.1, 0.9, 0.2, 1)',
                  willChange: 'transform',
                }}
              >
                <div
                  className="h-full w-full [&_svg]:block [&_svg]:h-full [&_svg]:w-full [&_svg]:max-w-none"
                  dangerouslySetInnerHTML={{ __html: svg }}
                />
              </div>

              {/* Subtle Floating Bottom Pill */}
              <div className="pointer-events-none absolute bottom-4 left-1/2 -translate-x-1/2 flex items-center gap-3 rounded-full border border-line/70 bg-panel/90 px-4 py-1.5 text-xs text-muted shadow-md backdrop-blur-md">
                <span>Drag to pan</span>
                <span className="text-line">•</span>
                <span>Scroll to zoom</span>
                <span className="text-line">•</span>
                <span>Double-click to fit</span>
                <span className="hidden sm:inline text-line">•</span>
                <span className="hidden sm:inline font-mono text-[11px] opacity-75">
                  [+] [-] [0] [F]
                </span>
              </div>
            </div>

            {/* Mermaid Source Code Drawer */}
            {showCode && (
              <aside className="w-80 shrink-0 border-l border-line bg-panel p-4 flex flex-col gap-3 shadow-xl transition-all">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-muted">
                    <Code2 size={13} className="text-accent" />
                    <span>Mermaid Source</span>
                  </div>
                  <button
                    type="button"
                    onClick={handleCopyCode}
                    className="flex items-center gap-1 rounded-md border border-line px-2 py-1 text-xs font-medium text-muted hover:border-accent hover:text-fg"
                  >
                    {copiedCode ? (
                      <>
                        <Check size={12} className="text-ok" /> Copied
                      </>
                    ) : (
                      <>
                        <Copy size={12} /> Copy
                      </>
                    )}
                  </button>
                </div>

                <div className="flex-1 overflow-auto rounded-lg border border-line bg-code p-3 font-mono text-[12px] leading-5 text-code-fg">
                  <pre className="whitespace-pre-wrap">{source}</pre>
                </div>
              </aside>
            )}
          </div>
        </RDialog.Content>
      </RDialog.Portal>
    </RDialog.Root>
  );
}
