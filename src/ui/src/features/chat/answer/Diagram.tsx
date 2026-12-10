import { Check, Copy, Maximize2, Sparkles } from 'lucide-react';
import type mermaidLib from 'mermaid';
import { useEffect, useId, useState } from 'react';
import { DiagramViewerModal } from '@/components/diagram/DiagramViewerModal';
import { cn } from '@/lib/cn';

type Mermaid = typeof mermaidLib;
let loader: Promise<Mermaid> | null = null;

/** A colourful, readable palette for Mermaid's `base` theme (PR-07): indigo services, teal data, amber external, soft subgraph panels. */
export function mermaidTheme(dark: boolean) {
  return dark
    ? {
        darkMode: true,
        background: '#111827',
        fontSize: '14px',
        primaryColor: '#312e81', primaryTextColor: '#e0e7ff', primaryBorderColor: '#818cf8',
        secondaryColor: '#134e4a', secondaryTextColor: '#ccfbf1', secondaryBorderColor: '#2dd4bf',
        tertiaryColor: '#422006', tertiaryTextColor: '#fef3c7', tertiaryBorderColor: '#f59e0b',
        lineColor: '#94a3b8', textColor: '#e2e8f0',
        clusterBkg: 'rgba(99,102,241,0.08)', clusterBorder: '#6366f1',
        edgeLabelBackground: '#1e293b',
        actorBkg: '#312e81', actorBorder: '#818cf8', actorTextColor: '#e0e7ff', actorLineColor: '#64748b',
        signalColor: '#cbd5e1', signalTextColor: '#e2e8f0', labelBoxBkgColor: '#134e4a', labelBoxBorderColor: '#2dd4bf', labelTextColor: '#ccfbf1',
        loopTextColor: '#e2e8f0', noteBkgColor: '#422006', noteBorderColor: '#f59e0b', noteTextColor: '#fef3c7',
        activationBkgColor: '#4338ca', activationBorderColor: '#a5b4fc', sequenceNumberColor: '#0f172a',
        cScale0: '#4f46e5', cScale1: '#0d9488', cScale2: '#d97706', cScale3: '#db2777', cScale4: '#2563eb', cScale5: '#16a34a',
      }
    : {
        darkMode: false,
        background: '#ffffff',
        fontSize: '14px',
        primaryColor: '#e0e7ff', primaryTextColor: '#1e1b4b', primaryBorderColor: '#6366f1',
        secondaryColor: '#ccfbf1', secondaryTextColor: '#134e4a', secondaryBorderColor: '#14b8a6',
        tertiaryColor: '#fef3c7', tertiaryTextColor: '#78350f', tertiaryBorderColor: '#f59e0b',
        lineColor: '#64748b', textColor: '#0f172a',
        clusterBkg: '#f5f7ff', clusterBorder: '#a5b4fc',
        edgeLabelBackground: '#ffffff',
        actorBkg: '#e0e7ff', actorBorder: '#6366f1', actorTextColor: '#1e1b4b', actorLineColor: '#94a3b8',
        signalColor: '#334155', signalTextColor: '#0f172a', labelBoxBkgColor: '#ccfbf1', labelBoxBorderColor: '#14b8a6', labelTextColor: '#134e4a',
        loopTextColor: '#0f172a', noteBkgColor: '#fef3c7', noteBorderColor: '#f59e0b', noteTextColor: '#78350f',
        activationBkgColor: '#c7d2fe', activationBorderColor: '#6366f1', sequenceNumberColor: '#ffffff',
        cScale0: '#6366f1', cScale1: '#14b8a6', cScale2: '#f59e0b', cScale3: '#ec4899', cScale4: '#3b82f6', cScale5: '#22c55e',
      };
}

/** The app theme: `<html data-theme="light|dark">` wins; with no attribute, follow the system setting. */
export function isDarkTheme(): boolean {
  if (typeof document === 'undefined') return false;
  const t = document.documentElement.getAttribute('data-theme');
  if (t === 'dark') return true;
  if (t === 'light') return false;
  return typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-color-scheme: dark)').matches;
}

/** Live theme: re-reads on a `data-theme` change (MutationObserver) and on an OS light/dark switch (media listener). */
export function useDarkTheme(): boolean {
  const [dark, setDark] = useState(isDarkTheme);
  useEffect(() => {
    const update = () => setDark(isDarkTheme());
    const mo = typeof MutationObserver !== 'undefined' ? new MutationObserver(update) : null;
    mo?.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    const mq = window.matchMedia?.('(prefers-color-scheme: dark)');
    mq?.addEventListener?.('change', update);
    return () => {
      mo?.disconnect();
      mq?.removeEventListener?.('change', update);
    };
  }, []);
  return dark;
}

let configuredDark: boolean | null = null;

/** Mermaid is loaded on first use (it is large) and set to its strictest mode: no click handlers, sanitised labels.
 * It is re-initialised whenever the theme changes, so diagrams follow light/dark without a reload. */
function loadMermaid(dark: boolean): Promise<Mermaid> {
  loader ??= import('mermaid').then((m) => m.default);
  return loader.then((m) => {
    if (configuredDark !== dark) {
      m.initialize({
        startOnLoad: false,
        securityLevel: 'strict',
        theme: 'base',
        themeVariables: mermaidTheme(dark),
        fontFamily: 'inherit',
        flowchart: { htmlLabels: false, curve: 'basis', padding: 12, nodeSpacing: 40, rankSpacing: 50 },
        sequence: { showSequenceNumbers: true, actorMargin: 60, mirrorActors: false, boxMargin: 8, noteMargin: 10 },
      });
      configuredDark = dark;
    }
    return m;
  });
}

/** A diagram rendered from Mermaid text with full zoom, pan, fullscreen, and source controls. */
export function Diagram({
  source,
  alt,
  caption,
}: {
  source: string;
  alt?: string | undefined;
  caption?: string | undefined;
}) {
  const id = 'mmd' + useId().replace(/[^a-zA-Z0-9]/g, '');
  const [svg, setSvg] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [big, setBig] = useState(false);
  const [copied, setCopied] = useState(false);
  const dark = useDarkTheme();

  useEffect(() => {
    let alive = true;
    setFailed(false);
    loadMermaid(dark)
      .then((m) => m.render(id, source))
      .then((r) => alive && setSvg(r.svg))
      .catch(() => alive && setFailed(true));
    return () => {
      alive = false;
    };
  }, [source, id, dark]);

  const copySource = async (e: React.MouseEvent) => {
    e.stopPropagation();
    try {
      await navigator.clipboard.writeText(source);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // ignore
    }
  };

  if (failed) {
    return (
      <figure data-testid="diagram-fallback" className="my-3">
        <div className="relative overflow-hidden rounded-xl border border-line bg-code p-3">
          <div className="mb-2 flex items-center justify-between text-xs text-muted">
            <span className="font-mono">Mermaid source</span>
            <button
              type="button"
              onClick={copySource}
              aria-label="Copy Mermaid source"
              className="flex items-center gap-1 rounded-md border border-line/40 px-2 py-0.5 text-xs text-code-fg hover:border-accent hover:text-accent"
            >
              {copied ? <Check size={12} className="text-ok" /> : <Copy size={12} />}
              <span>{copied ? 'Copied' : 'Copy'}</span>
            </button>
          </div>
          <pre className="overflow-x-auto font-mono text-[12.5px] leading-5 text-code-fg">
            <code>{source}</code>
          </pre>
        </div>
        {caption && <figcaption className="mt-1.5 text-xs text-muted">{caption}</figcaption>}
      </figure>
    );
  }

  return (
    <figure data-testid="diagram" className="group relative my-3">
      {/* Inline interactive card: click to open zoomable viewer */}
      <div
        role="img"
        aria-label={alt || 'Diagram'}
        onClick={() => svg && setBig(true)}
        className={cn(
          'relative flex min-h-24 items-center justify-center overflow-x-auto rounded-xl border border-line bg-panel p-4 transition-all duration-150',
          svg ? 'cursor-pointer hover:border-accent/50 hover:shadow-md' : 'motion-safe:animate-pulse text-xs text-muted',
          '[&_svg]:h-auto [&_svg]:max-w-full [&_svg]:select-none',
        )}
        dangerouslySetInnerHTML={svg ? { __html: svg } : undefined}
      >
        {svg ? undefined : 'Drawing diagram…'}
      </div>

      {/* Floating inline action bar */}
      {svg && (
        <div className="absolute right-3 top-3 flex items-center gap-1.5 opacity-90 transition-opacity group-hover:opacity-100 sm:opacity-0 sm:group-hover:opacity-100">
          <button
            type="button"
            onClick={copySource}
            aria-label="Copy Mermaid source"
            title="Copy Mermaid code"
            className="flex h-7 items-center gap-1 rounded-lg border border-line bg-panel/90 px-2 text-xs font-medium text-muted shadow-xs backdrop-blur-xs transition-colors hover:border-accent hover:text-fg"
          >
            {copied ? <Check size={12} className="text-ok" /> : <Copy size={12} />}
            <span className="hidden sm:inline">{copied ? 'Copied' : 'Code'}</span>
          </button>

          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              setBig(true);
            }}
            aria-label="Enlarge diagram"
            title="Expand and zoom diagram"
            className="flex h-7 items-center gap-1.5 rounded-lg border border-line bg-panel/90 px-2.5 text-xs font-medium text-muted shadow-xs backdrop-blur-xs transition-colors hover:border-accent hover:text-fg"
          >
            <Maximize2 size={13} />
            <span className="hidden sm:inline">Zoom</span>
          </button>
        </div>
      )}

      {/* Caption */}
      {caption && (
        <figcaption className="mt-1.5 flex items-center gap-1.5 text-xs text-muted">
          <Sparkles size={12} className="shrink-0 text-accent" />
          <span>{caption}</span>
        </figcaption>
      )}

      {/* Modern Interactive Diagram Viewer Modal */}
      {svg && (
        <DiagramViewerModal
          open={big}
          onOpenChange={setBig}
          svg={svg}
          source={source}
          title={alt || 'Diagram'}
          caption={caption}
        />
      )}
    </figure>
  );
}
export { DiagramViewerModal };
