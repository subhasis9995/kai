import { describe, expect, it } from 'vitest';
import { capLines, languageFor, splitHighlighted } from './codeLang';

describe('languageFor', () => {
  it.each([
    ['sum_app.py', 'python'], ['a/b/App.java', 'java'], ['run.sh', 'bash'], ['x.bash', 'bash'], ['pom.xml', 'xml'], ['index.html', 'xml'],
    ['a.json', 'json'], ['c.yml', 'yaml'], ['c.yaml', 'yaml'], ['pyproject.toml', 'ini'], ['README.md', 'markdown'], ['s.css', 'css'],
    ['q.sql', 'sql'], ['main.go', 'go'], ['lib.rs', 'rust'], ['a.c', 'c'], ['a.cpp', 'cpp'], ['a.js', 'javascript'], ['a.jsx', 'javascript'],
    ['a.ts', 'typescript'], ['a.tsx', 'typescript'], [String.raw`C:\ws\x.PY`, 'python'],
  ])('%s -> %s', (name, lang) => expect(languageFor(name)).toBe(lang));

  it('chooses by file name for dotfiles and special files', () => {
    expect(languageFor('.gitignore')).toBe('gitignore');
    expect(languageFor('proj/.env')).toBe('ini');
    expect(languageFor('.env.local')).toBe('ini');
    expect(languageFor('Dockerfile')).toBe('dockerfile');
    expect(languageFor('Makefile')).toBe('makefile');
  });

  it('falls back to null for unknown types', () => {
    expect(languageFor('data.xyz')).toBeNull();
    expect(languageFor('LICENSE')).toBeNull();
    expect(languageFor('')).toBeNull();
  });
});

describe('capLines', () => {
  it('keeps a small file whole', () => {
    expect(capLines('a\nb\n', 10)).toEqual({ text: 'a\nb\n', total: 2, shown: 2, capped: false });
  });
  it('caps a big file and reports the total', () => {
    const text = Array.from({ length: 50 }, (_, i) => `l${i}`).join('\n');
    const r = capLines(text, 5);
    expect(r.capped).toBe(true);
    expect(r.total).toBe(50);
    expect(r.text.split('\n')).toHaveLength(5);
  });
});

describe('splitHighlighted', () => {
  it('reopens spans across line breaks so every line is balanced', () => {
    const lines = splitHighlighted('<span class="hljs-comment">/* a\nb */</span>\nx');
    expect(lines).toEqual(['<span class="hljs-comment">/* a</span>', '<span class="hljs-comment">b */</span>', 'x']);
  });
});
