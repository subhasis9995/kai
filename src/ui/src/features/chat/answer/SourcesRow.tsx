import { useState } from 'react';
import type { AnswerSource } from './types';

/** "Sources  ① redbus.in  ② railyatri.in  +3 more": numbered chips, host only, full title on hover (ADR-013 D4). */
export function SourcesRow({ sources, max = 4 }: { sources: AnswerSource[]; max?: number }) {
  const [all, setAll] = useState(false);
  if (!sources.length) return null;
  const shown = all ? sources : sources.slice(0, max);
  return (
    <div className="mt-2.5 flex flex-wrap items-center gap-1.5 border-t border-line/70 pt-2 text-xs" data-testid="sources-row">
      <span className="mr-0.5 text-muted">Sources</span>
      {shown.map((s) => (
        <a
          key={s.n}
          href={s.url}
          target="_blank"
          rel="noopener noreferrer"
          title={s.fetched ? `${s.title} · fetched ${s.fetched}` : s.title}
          aria-label={`Source ${s.n}: ${s.title}, ${s.host ?? ''}`}
          className="inline-flex max-w-[14rem] items-center gap-1 rounded-full border border-line bg-bg px-2 py-0.5 text-fg no-underline hover:border-accent"
        >
          <span className="font-semibold tabular-nums text-accent">{s.n}</span>
          <span className="truncate">{s.host || s.title}</span>
        </a>
      ))}
      {sources.length > max && (
        <button type="button" onClick={() => setAll(!all)} className="cursor-pointer text-muted hover:text-fg">
          {all ? 'Show less' : `+${sources.length - max} more`}
        </button>
      )}
    </div>
  );
}
