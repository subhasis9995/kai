import { describe, expect, it } from 'vitest';
import { changedCount, diffLines } from './diff';

describe('diffLines', () => {
  it('marks added and removed lines and keeps the rest', () => {
    const d = diffLines('# PRD\nR1 add\nR2 list', '# PRD\nR1 add\nR1b edit\nR2 list\nR3 export');
    expect(d.filter((l) => l.kind === 'add').map((l) => l.text)).toEqual(['R1b edit', 'R3 export']);
    expect(d.filter((l) => l.kind === 'del')).toEqual([]);
    expect(d.filter((l) => l.kind === 'same').map((l) => l.text)).toEqual(['# PRD', 'R1 add', 'R2 list']);
  });

  it('shows a replaced line as one removal and one addition', () => {
    expect(diffLines('a\nb\nc', 'a\nB\nc')).toEqual([
      { kind: 'same', text: 'a' }, { kind: 'del', text: 'b' }, { kind: 'add', text: 'B' }, { kind: 'same', text: 'c' },
    ]);
  });

  it('identical text has no changes and empty inputs work', () => {
    expect(changedCount(diffLines('x\ny', 'x\ny'))).toBe(0);
    expect(diffLines('', 'a').filter((l) => l.kind === 'add')).toHaveLength(1);
  });

  it('a huge pair falls back instead of computing a giant table', () => {
    const d = diffLines('a\nb\nc\nd', 'w\nx\ny\nz', 4);
    expect(d.filter((l) => l.kind === 'del')).toHaveLength(4);
    expect(d.filter((l) => l.kind === 'add')).toHaveLength(4);
  });
});
