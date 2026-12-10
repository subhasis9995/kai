import { create } from 'zustand';

export interface Toast {
  id: number;
  title: string;
  body?: string;
  kind: 'info' | 'success' | 'error';
}

/** Theme choice: 'system' leaves <html> without data-theme so CSS follows the OS setting. */
export type ThemeChoice = 'system' | 'light' | 'dark';

export type CompanionKind = 'task' | 'browser' | 'terminal' | 'mail' | 'run';

export interface CompanionTarget {
  kind: CompanionKind;
  id?: string | number | null;
  title?: string | null;
  url?: string | null;
}

interface UiState {
  dockOpen: boolean;
  setDockOpen: (v: boolean) => void;
  paletteOpen: boolean;
  setPaletteOpen: (v: boolean) => void;
  companion: CompanionTarget | null;
  openCompanion: (c: CompanionTarget | null) => void;
  taskPanel: number | null; // task id shown in the right-hand log panel
  pendingTag: { kind: 'agent' | 'skill'; name: string } | null; // PG-02: set by the Garden's "Use in chat", taken by the chat box
  setPendingTag: (t: { kind: 'agent' | 'skill'; name: string } | null) => void;
  openTask: (id: number | null) => void;
  speakReplies: boolean;
  setSpeakReplies: (v: boolean) => void;
  /** Voice for spoken replies: a natural voice id (see /api/voice/tts/voices) or 'device' (this computer's own voice). */
  voice: VoicePref;
  setVoice: (v: VoicePref) => void;
  toasts: Toast[];
  toast: (t: Omit<Toast, 'id'>) => void;
  dismissToast: (id: number) => void;
  sessionId: string | null; // dock chat session (persisted)
  setSessionId: (id: string | null) => void;
  sidebarCollapsed: boolean;
  setSidebarCollapsed: (v: boolean) => void;
  toggleSidebar: () => void;
  theme: ThemeChoice;
  setTheme: (t: ThemeChoice) => void;
}

let nextToast = 1;

function load(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}
function save(key: string, value: string | null) {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch {
    /* storage unavailable: keep in memory only */
  }
}

export interface VoicePref {
  id: string;            // 'device' or a natural voice id
  gender: 'female' | 'male';
  rate: number;          // 0.6 .. 1.6
  deviceName?: string;   // a specific voice installed on this computer
}
const VOICE_KEY = 'kai.voice';
const DEFAULT_VOICE: VoicePref = { id: 'device', gender: 'female', rate: 1 };
function readVoice(): VoicePref {
  try {
    const v = JSON.parse(load(VOICE_KEY) ?? 'null') as Partial<VoicePref> | null;
    if (v && typeof v.id === 'string') return { ...DEFAULT_VOICE, ...v, rate: Math.min(1.6, Math.max(0.6, Number(v.rate) || 1)) };
  } catch {
    /* corrupt value: use the default */
  }
  return DEFAULT_VOICE;
}

const THEME_KEY = 'kai.theme';

function readTheme(): ThemeChoice {
  const v = load(THEME_KEY);
  return v === 'light' || v === 'dark' ? v : 'system';
}

/** Put the choice on <html>: data-theme="light|dark", or no attribute for "follow the system". */
export function applyTheme(t: ThemeChoice) {
  try {
    const root = document.documentElement;
    if (t === 'system') root.removeAttribute('data-theme');
    else root.setAttribute('data-theme', t);
  } catch {
    /* no DOM (tests without jsdom): nothing to apply */
  }
}

const initialTheme = readTheme();
applyTheme(initialTheme);

export const useUi = create<UiState>((set, get) => ({
  sidebarCollapsed: load('kai.sidebar.collapsed') === '1',
  setSidebarCollapsed: (v) => {
    save('kai.sidebar.collapsed', v ? '1' : '0');
    set({ sidebarCollapsed: v });
  },
  toggleSidebar: () => {
    const next = !get().sidebarCollapsed;
    save('kai.sidebar.collapsed', next ? '1' : '0');
    set({ sidebarCollapsed: next });
  },
  theme: initialTheme,
  setTheme: (t) => {
    save(THEME_KEY, t === 'system' ? null : t);
    applyTheme(t);
    set({ theme: t });
  },
  dockOpen: false,
  setDockOpen: (v) => set({ dockOpen: v }),
  paletteOpen: false,
  setPaletteOpen: (v) => set({ paletteOpen: v }),
  companion: null,
  openCompanion: (c) =>
    set({
      companion: c,
      taskPanel: c?.kind === 'task' && typeof c.id === 'number' ? c.id : null,
    }),
  taskPanel: null,
  pendingTag: null,
  setPendingTag: (pendingTag) => set({ pendingTag }),
  openTask: (id) =>
    set({
      taskPanel: id,
      companion: id !== null ? { kind: 'task', id } : null,
    }),
  voice: readVoice(),
  setVoice: (v) => {
    save(VOICE_KEY, JSON.stringify(v));
    set({ voice: v });
  },
  speakReplies: load('kk.speak') === '1',
  setSpeakReplies: (v) => {
    save('kk.speak', v ? '1' : '0');
    set({ speakReplies: v });
  },
  toasts: [],
  toast: (t) => {
    const id = nextToast++;
    set({ toasts: [...get().toasts.slice(-3), { ...t, id }] });
    setTimeout(() => get().dismissToast(id), t.kind === 'error' ? 8000 : 5000);
  },
  dismissToast: (id) => set({ toasts: get().toasts.filter((t) => t.id !== id) }),
  sessionId: load('kk.dock'),
  setSessionId: (id) => {
    save('kk.dock', id);
    set({ sessionId: id });
  },
}));
