import { describe, expect, it } from 'vitest';
import { chunkSentences, detectLang, pickVoice, silenceDetector, speakable } from './voice';

describe('speakable', () => {
  it('strips markdown, links, citations and the Sources footer', () => {
    const out = speakable('**Hello** [1] see [the Hindu](https://h.com/x) `code`\n\n- item one\n\nSources:\n[1] T - https://x');
    expect(out).toContain('Hello');
    expect(out).toContain('the Hindu');
    expect(out).toContain('item one');
    for (const bad of ['https', '[1]', 'Sources', '*', '`']) expect(out).not.toContain(bad);
  });
  it('does not read tables or code blocks aloud', () => {
    const out = speakable('Verdict A.\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n```py\nprint(1)\n```');
    expect(out).not.toContain('print');
    expect(out).not.toContain('|');
    expect(out).toContain('Verdict A');
  });
});

describe('chunkSentences', () => {
  it('splits English and Bengali danda sentences within the limit', () => {
    const out = chunkSentences('First one. Second one? Third! আজ ভালো দিন। কাল দেখা হবে।', 20);
    expect(out.every((c) => c.length <= 20)).toBe(true);
    expect(out.length).toBeGreaterThanOrEqual(4);
  });
  it('breaks a very long sentence on spaces', () => {
    const out = chunkSentences('word '.repeat(100), 60);
    expect(out.length).toBeGreaterThan(5);
    expect(out.every((c) => c.length <= 60)).toBe(true);
  });
});

describe('detectLang / pickVoice', () => {
  const voices = [
    { name: 'Online Natural', lang: 'en-IN', localService: false },
    { name: 'David', lang: 'en-US', localService: true },
    { name: 'Heera', lang: 'en-IN', localService: true },
    { name: 'Tanishaa', lang: 'bn-IN', localService: false },
  ];
  it('detects Bengali script', () => {
    expect(detectLang('আমি ভালো আছি')).toBe('bn');
    expect(detectLang('I am fine')).toBe('en');
  });
  it('prefers local Indian English, honours a saved voice, finds Bengali, returns null when none', () => {
    expect(pickVoice(voices, 'en')?.name).toBe('Heera');
    expect(pickVoice(voices, 'en', 'David')?.name).toBe('David');
    expect(pickVoice(voices, 'bn')?.name).toBe('Tanishaa');
    expect(pickVoice(voices.slice(0, 2), 'bn')).toBeNull();
    expect(pickVoice([], 'en')).toBeNull();
  });
});

describe('silenceDetector', () => {
  it('needs speech first, then fires after the hold time', () => {
    const f = silenceDetector({ threshold: 0.02, holdMs: 1000, minSpeechMs: 200 });
    const seq = [f(0, 0), f(0, 500), f(0.1, 600), f(0.1, 900), f(0, 1200), f(0, 1700), f(0, 2000)];
    expect(seq).toEqual([false, false, false, false, false, false, true]);
  });
});
