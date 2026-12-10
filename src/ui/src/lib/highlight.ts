import type { HLJSApi } from 'highlight.js';
import type { Lang } from './codeLang';

let core: Promise<HLJSApi> | null = null;

/** highlight.js core with only the languages we map; loaded on first use so it stays out of the main bundle. */
function load(): Promise<HLJSApi> {
  core ??= (async () => {
    const [{ default: hljs }, ...mods] = await Promise.all([
      import('highlight.js/lib/core'),
      import('highlight.js/lib/languages/python'), import('highlight.js/lib/languages/javascript'),
      import('highlight.js/lib/languages/typescript'), import('highlight.js/lib/languages/java'),
      import('highlight.js/lib/languages/bash'), import('highlight.js/lib/languages/xml'),
      import('highlight.js/lib/languages/json'), import('highlight.js/lib/languages/yaml'),
      import('highlight.js/lib/languages/ini'), import('highlight.js/lib/languages/markdown'),
      import('highlight.js/lib/languages/css'), import('highlight.js/lib/languages/sql'),
      import('highlight.js/lib/languages/go'), import('highlight.js/lib/languages/rust'),
      import('highlight.js/lib/languages/c'), import('highlight.js/lib/languages/cpp'),
      import('highlight.js/lib/languages/dockerfile'), import('highlight.js/lib/languages/makefile'),
    ]);
    const names = ['python', 'javascript', 'typescript', 'java', 'bash', 'xml', 'json', 'yaml', 'ini', 'markdown', 'css', 'sql', 'go', 'rust', 'c', 'cpp', 'dockerfile', 'makefile'];
    names.forEach((n, i) => hljs.registerLanguage(n, mods[i]!.default));
    hljs.registerLanguage('gitignore', (h) => ({
      name: 'gitignore',
      contains: [h.HASH_COMMENT_MODE, { className: 'meta', begin: /^!/ }, { className: 'keyword', begin: /\*\*?|\?/ }],
    }));
    return hljs;
  })();
  return core;
}

/** Highlighted HTML (escaped by highlight.js, safe to inject) or null when it cannot be highlighted. */
export async function highlightCode(code: string, lang: Lang): Promise<string | null> {
  try {
    const hljs = await load();
    return hljs.highlight(code, { language: lang, ignoreIllegals: true }).value;
  } catch {
    return null;
  }
}
