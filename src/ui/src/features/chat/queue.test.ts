import { describe, expect, it } from 'vitest';
import { loadDraft, saveDraft } from './draft';
import { initialQueue, MAX_QUEUE, queueReducer, type QueueState } from './queue';

const add = (s: QueueState, t: string) => queueReducer(s, { type: 'add', text: t });

describe('queue', () => {
  it('adds in order, ignores blanks, caps the length', () => {
    let s = add(add(add(initialQueue, 'a'), '   '), 'b');
    expect(s.items.map((i) => i.text)).toEqual(['a', 'b']);
    for (let i = 0; i < 20; i++) s = add(s, `m${i}`);
    expect(s.items).toHaveLength(MAX_QUEUE);
  });
  it('shift runs the oldest first; remove and move-up work by id', () => {
    let s = add(add(add(initialQueue, 'a'), 'b'), 'c');
    s = queueReducer(s, { type: 'up', id: s.items[2]!.id });
    expect(s.items.map((i) => i.text)).toEqual(['a', 'c', 'b']);
    s = queueReducer(s, { type: 'remove', id: s.items[0]!.id });
    expect(s.items.map((i) => i.text)).toEqual(['c', 'b']);
    s = queueReducer(s, { type: 'shift' });
    expect(s.items.map((i) => i.text)).toEqual(['b']);
    expect(queueReducer(s, { type: 'up', id: s.items[0]!.id })).toBe(s);        // first item cannot move up
  });
  it('pause only applies when something is queued; removing the last item un-pauses', () => {
    expect(queueReducer(initialQueue, { type: 'pause' }).paused).toBe(false);
    let s = queueReducer(add(initialQueue, 'a'), { type: 'pause' });
    expect(s.paused).toBe(true);
    s = queueReducer(s, { type: 'remove', id: s.items[0]!.id });
    expect(s.paused).toBe(false);
    s = queueReducer(queueReducer(add(initialQueue, 'x'), { type: 'pause' }), { type: 'resume' });
    expect(s.paused).toBe(false);
  });
});

describe('draft', () => {
  it('round-trips per chat, clears when empty, and never throws when storage is broken', () => {
    saveDraft('s1', 'hello');
    saveDraft('s2', 'other');
    expect(loadDraft('s1')).toBe('hello');
    expect(loadDraft('s2')).toBe('other');
    expect(loadDraft(null)).toBe('');
    saveDraft('s1', '');
    expect(loadDraft('s1')).toBe('');
    const orig = Storage.prototype.getItem;
    Storage.prototype.getItem = () => { throw new Error('blocked'); };
    expect(loadDraft('s2')).toBe('');
    Storage.prototype.getItem = orig;
  });
});
