import { ExternalLink } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { capLines, DEFAULT_MAX_LINES, languageFor, splitHighlighted } from '@/lib/codeLang';
import { highlightCode } from '@/lib/highlight';

const escapeHtml = (s: string) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

interface Props {
  code: string;
  /** File name or path; picks the language. Unknown names render plain. */
  filename: string;
  maxLines?: number;
  /** Where the whole file can be opened when it was capped. */
  rawHref?: string;
  /** The source itself was cut off by the server. */
  truncatedNote?: string;
}

/** Editor-like read-only viewer: fills its parent, scrolls both ways inside itself, sticky line numbers, highlighted by file name. */
export function CodeView({ code, filename, maxLines = DEFAULT_MAX_LINES, rawHref, truncatedNote }: Props) {
  const lang = languageFor(filename);
  const cap = useMemo(() => capLines(code, maxLines), [code, maxLines]);
  const plain = useMemo(() => cap.text.split('\n').map(escapeHtml), [cap.text]);
  const [hl, setHl] = useState<{ key: string; lines: string[] } | null>(null);
  const key = `${lang}:${cap.text.length}:${filename}`;

  useEffect(() => {
    if (!lang) return;
    let live = true;
    void highlightCode(cap.text, lang).then((html) => {
      if (live && html != null) setHl({ key, lines: splitHighlighted(html) });
    });
    return () => {
      live = false;
    };
  }, [cap.text, lang, key]);

  const lines = hl?.key === key ? hl.lines : plain;
  const gutter = String(lines.length).length;
  return (
    <div className="hl flex h-full min-h-0 flex-col bg-[var(--hl-bg)] text-[var(--hl-fg)]">
      <div role="region" aria-label={`Source of ${filename}`} tabIndex={0} data-lang={lang ?? 'plain'} className="min-h-0 flex-1 overflow-auto overscroll-contain font-mono text-[12.5px] leading-[1.6]">
        <div className="flex min-w-max">
          <pre aria-hidden className="sticky left-0 z-10 m-0 select-none border-r border-[var(--hl-line)] bg-[var(--hl-bg)] py-2.5 pl-3 pr-2 text-right text-[var(--hl-gutter)]" style={{ minWidth: `${gutter + 2}ch` }}>
            {lines.map((_, i) => `${i + 1}\n`).join('')}
          </pre>
          <pre className="m-0 flex-1 py-2.5 pl-3 pr-4">
            <code dangerouslySetInnerHTML={{ __html: lines.join('\n') }} />
          </pre>
        </div>
      </div>
      {(cap.capped || truncatedNote) && (
        <div role="note" className="flex shrink-0 flex-wrap items-center gap-x-3 border-t border-[var(--hl-line)] px-3 py-1.5 text-xs text-[var(--hl-gutter)]">
          {cap.capped && <span>Showing first {cap.shown.toLocaleString()} of {cap.total.toLocaleString()} lines.</span>}
          {truncatedNote && <span>{truncatedNote}</span>}
          {rawHref && (
            <a href={rawHref} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 font-medium text-accent hover:underline">
              Open the whole file <ExternalLink size={11} />
            </a>
          )}
        </div>
      )}
    </div>
  );
}
