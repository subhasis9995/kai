import type { AnswerSource } from './types';

/** Host name for a source chip: never the full URL (ADR-013 D4). */
export function hostOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, '');
  } catch {
    return '';
  }
}

const HEAD = /^\s*(?:\*\*)?(?:sources?|references|citations)(?:\*\*)?\s*:?\s*(?:\*\*)?\s*$/i;
const LINE = /^\s*(?:[-*]\s*)?\[?(\d{1,2})[\].)]\s*(.*)$/;
const URL_RX = /https?:\/\/[^\s<>()[\]"']+[^\s<>()[\]"'.,;:!?]/;

function parseLine(line: string): AnswerSource | null {
  const m = LINE.exec(line);
  if (!m) return null;
  const rest = m[2] ?? '';
  const md = /\[([^\]\n]+)\]\((https?:\/\/[^)\s]+)\)/.exec(rest);
  if (md) return { n: Number(m[1]), title: md[1]!, url: md[2]!, host: hostOf(md[2]!) };
  const u = URL_RX.exec(rest);
  if (!u) return null;
  const title = (rest.slice(0, u.index) + rest.slice(u.index + u[0].length)).replace('()', '').replace(/[\s\-–|:(]+$/, '').trim();
  return { n: Number(m[1]), title: title || hostOf(u[0]), url: u[0], host: hostOf(u[0]) };
}

/** Older replies (before ADR-013) carry a trailing "Sources:" block in the text: split it off so it shows as chips. */
export function splitLegacySources(content: string): { text: string; sources: AnswerSource[] } {
  const lines = content.split('\n');
  for (let i = lines.length - 1; i >= 0; i--) {
    if (HEAD.test(lines[i]!)) {
      const tail = lines.slice(i + 1).filter((l) => l.trim());
      const parsed = tail.map(parseLine);
      if (tail.length && parsed.every(Boolean)) return { text: lines.slice(0, i).join('\n').trimEnd(), sources: parsed as AnswerSource[] };
      break;
    }
  }
  return { text: content, sources: [] };
}

/** meta.sources (any shape the server ever sent) -> chips, with host filled in. */
export function normaliseSources(raw: unknown): AnswerSource[] {
  if (!Array.isArray(raw)) return [];
  return raw
    .map((s, i): AnswerSource | null => {
      const o = (s ?? {}) as Record<string, unknown>;
      const url = typeof o['url'] === 'string' ? o['url'] : '';
      if (!/^https?:\/\//i.test(url)) return null;
      const n = typeof o['n'] === 'number' ? o['n'] : i + 1;
      const title = typeof o['title'] === 'string' && o['title'] ? o['title'] : hostOf(url);
      return { n, title, url, host: typeof o['host'] === 'string' && o['host'] ? o['host'] : hostOf(url), ...(typeof o['fetched'] === 'string' ? { fetched: o['fetched'] } : {}) };
    })
    .filter((s): s is AnswerSource => s !== null);
}

/** Copy text: the answer plus its sources as markdown links. */
export function copyText(text: string, sources: AnswerSource[]): string {
  if (!sources.length) return text;
  return `${text}\n\nSources:\n${sources.map((s) => `[${s.n}] [${s.title}](${s.url})`).join('\n')}`;
}

/** "[2]" markers -> markdown links the renderer turns into small superscript chips. */
export function linkCites(text: string, sources: AnswerSource[]): string {
  if (!sources.length) return text;
  const by = new Map(sources.map((s) => [s.n, s]));
  return text.replace(/\[(\d{1,2})\](?!\()/g, (all, d: string) => {
    const s = by.get(Number(d));
    return s ? `[${d}](${s.url})` : all;
  });
}
