export type DiffLine = { kind: 'same' | 'add' | 'del'; text: string };

/** Line diff by longest common subsequence. Documents are small, but a huge pair falls back to "all removed, all added" instead of freezing the page. */
export function diffLines(before: string, after: string, cap = 4_000_000): DiffLine[] {
  const a = before.split('\n');
  const b = after.split('\n');
  let start = 0;
  while (start < a.length && start < b.length && a[start] === b[start]) start++;
  let endA = a.length;
  let endB = b.length;
  while (endA > start && endB > start && a[endA - 1] === b[endB - 1]) {
    endA--;
    endB--;
  }
  const head: DiffLine[] = a.slice(0, start).map((text) => ({ kind: 'same', text }));
  const tail: DiffLine[] = a.slice(endA).map((text) => ({ kind: 'same', text }));
  const x = a.slice(start, endA);
  const y = b.slice(start, endB);
  if (x.length * y.length > cap) {
    return [...head, ...x.map((text): DiffLine => ({ kind: 'del', text })), ...y.map((text): DiffLine => ({ kind: 'add', text })), ...tail];
  }
  const w = y.length + 1;
  const t = new Uint32Array((x.length + 1) * w);
  for (let i = x.length - 1; i >= 0; i--) {
    for (let j = y.length - 1; j >= 0; j--) {
      t[i * w + j] = x[i] === y[j] ? t[(i + 1) * w + j + 1]! + 1 : Math.max(t[(i + 1) * w + j]!, t[i * w + j + 1]!);
    }
  }
  const mid: DiffLine[] = [];
  let i = 0;
  let j = 0;
  while (i < x.length && j < y.length) {
    if (x[i] === y[j]) {
      mid.push({ kind: 'same', text: x[i]! });
      i++;
      j++;
    } else if (t[(i + 1) * w + j]! >= t[i * w + j + 1]!) {
      mid.push({ kind: 'del', text: x[i++]! });
    } else {
      mid.push({ kind: 'add', text: y[j++]! });
    }
  }
  while (i < x.length) mid.push({ kind: 'del', text: x[i++]! });
  while (j < y.length) mid.push({ kind: 'add', text: y[j++]! });
  return [...head, ...mid, ...tail];
}

export const changedCount = (d: DiffLine[]) => d.filter((l) => l.kind !== 'same').length;
