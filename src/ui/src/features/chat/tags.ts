/** PG-02: tagging an agent or a skill in chat. A tag is just a slash word in front of the message (`/agent run <name> ...`, `/skill run <name> ...`),
 * so the send path, the stream and the stored message are exactly what they were; the bubble shows the chip instead of the raw words. */
export interface Tag { kind: 'agent' | 'skill'; name: string }

const TAGGED = /^\/(agent|skill)\s+run\s+([a-z0-9][a-z0-9_-]*)\s*([\s\S]*)$/i;
const AT = /(^|\s)@([a-z0-9_-]*)$/i;

export const withTag = (tag: Tag | null, text: string): string => (tag ? `/${tag.kind} run ${tag.name} ${text}`.trim() : text);

export function parseTagged(text: string): { tag: Tag; rest: string } | null {
  const m = TAGGED.exec((text ?? '').trim());
  return m ? { tag: { kind: m[1]!.toLowerCase() as Tag['kind'], name: m[2]! }, rest: (m[3] ?? '').trim() } : null;
}

/** The `@word` being typed at the end of the box, or null. */
export const atQuery = (text: string): string | null => AT.exec(text)?.[2]?.toLowerCase() ?? null;

/** Text with the trailing `@word` taken out (the tag replaces it). */
export const withoutAt = (text: string): string => text.replace(AT, '$1').replace(/\s+$/, (s) => (s.length ? ' ' : ''));
