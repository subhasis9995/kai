/** Follow-up queue (A-CH1): messages typed while a reply is running. Runs in order; Stop pauses it (tasks are not affected). */
export interface QueueItem {
  id: number;
  text: string;
}
export interface QueueState {
  items: QueueItem[];
  paused: boolean;
  next: number;
}
export type QueueAction =
  | { type: 'add'; text: string }
  | { type: 'shift' }
  | { type: 'remove'; id: number }
  | { type: 'up'; id: number }
  | { type: 'pause' }
  | { type: 'resume' }
  | { type: 'clear' };

export const initialQueue: QueueState = { items: [], paused: false, next: 1 };
export const MAX_QUEUE = 10;

export function queueReducer(s: QueueState, a: QueueAction): QueueState {
  switch (a.type) {
    case 'add': {
      const text = a.text.trim();
      if (!text || s.items.length >= MAX_QUEUE) return s;
      return { ...s, items: [...s.items, { id: s.next, text }], next: s.next + 1 };
    }
    case 'shift':
      return { ...s, items: s.items.slice(1) };
    case 'remove': {
      const items = s.items.filter((i) => i.id !== a.id);
      return { ...s, items, paused: items.length ? s.paused : false };
    }
    case 'up': {
      const i = s.items.findIndex((x) => x.id === a.id);
      if (i <= 0) return s;
      const items = [...s.items];
      [items[i - 1], items[i]] = [items[i]!, items[i - 1]!];
      return { ...s, items };
    }
    case 'pause':
      return s.items.length ? { ...s, paused: true } : s;
    case 'resume':
      return { ...s, paused: false };
    case 'clear':
      return { ...initialQueue, next: s.next };
  }
}
