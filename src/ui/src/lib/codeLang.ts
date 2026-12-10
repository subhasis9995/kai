/** Which highlight.js language to use for a file, chosen by its name. Pure, so it is cheap to test. */

export type Lang =
  | 'python' | 'javascript' | 'typescript' | 'java' | 'bash' | 'xml' | 'json' | 'yaml' | 'ini' | 'markdown'
  | 'css' | 'sql' | 'go' | 'rust' | 'c' | 'cpp' | 'dockerfile' | 'makefile' | 'gitignore';

const BY_EXT: Record<string, Lang> = {
  py: 'python', pyi: 'python', js: 'javascript', mjs: 'javascript', cjs: 'javascript', jsx: 'javascript',
  ts: 'typescript', tsx: 'typescript', java: 'java', sh: 'bash', bash: 'bash', zsh: 'bash',
  xml: 'xml', html: 'xml', htm: 'xml', svg: 'xml', xhtml: 'xml', json: 'json', jsonl: 'json',
  yaml: 'yaml', yml: 'yaml', toml: 'ini', ini: 'ini', cfg: 'ini', env: 'ini', properties: 'ini',
  md: 'markdown', markdown: 'markdown', css: 'css', scss: 'css', sql: 'sql', go: 'go', rs: 'rust',
  c: 'c', h: 'c', cpp: 'cpp', cc: 'cpp', cxx: 'cpp', hpp: 'cpp', hh: 'cpp', mk: 'makefile',
};

const BY_NAME: Record<string, Lang> = {
  '.gitignore': 'gitignore', '.dockerignore': 'gitignore', '.npmignore': 'gitignore', '.env': 'ini',
  dockerfile: 'dockerfile', makefile: 'makefile', gnumakefile: 'makefile', '.bashrc': 'bash', '.zshrc': 'bash',
};

/** Language for a path/file name, or null (render plain). The file name wins over the extension. */
export function languageFor(path: string): Lang | null {
  const name = (path.split(/[\\/]/).pop() ?? '').toLowerCase();
  if (!name) return null;
  const named = BY_NAME[name];
  if (named) return named;
  if (name.startsWith('.env.')) return 'ini';
  if (name.startsWith('dockerfile.')) return 'dockerfile';
  const dot = name.lastIndexOf('.');
  if (dot <= 0) return null;
  return BY_EXT[name.slice(dot + 1)] ?? null;
}

export const DEFAULT_MAX_LINES = 2000;

/** The first `max` lines of `text`, with the total, so a huge file never reaches the highlighter or the DOM. */
export function capLines(text: string, max = DEFAULT_MAX_LINES): { text: string; total: number; shown: number; capped: boolean } {
  const lines = text.split('\n');
  const total = text.endsWith('\n') ? lines.length - 1 : lines.length;
  if (total <= max) return { text, total, shown: total, capped: false };
  return { text: lines.slice(0, max).join('\n'), total, shown: max, capped: true };
}

/** Split highlight.js HTML into per-line fragments, closing and reopening spans across line breaks. */
export function splitHighlighted(html: string): string[] {
  const out: string[] = [];
  const open: string[] = [];
  let cur = '';
  const re = /<span[^>]*>|<\/span>|\n|[^<\n]+|</g;
  for (const m of html.matchAll(re)) {
    const t = m[0];
    if (t === '\n') {
      out.push(cur + '</span>'.repeat(open.length));
      cur = open.join('');
    } else {
      if (t.startsWith('<span')) open.push(t);
      else if (t === '</span>') open.pop();
      cur += t;
    }
  }
  out.push(cur + '</span>'.repeat(open.length));
  return out;
}
