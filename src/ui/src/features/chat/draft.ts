/** Per-chat unsent draft, kept across navigation and restarts. Storage may be unavailable: always fail soft. */
const key = (sid: string | null) => `kk.draft.${sid ?? 'new'}`;

export function loadDraft(sid: string | null): string {
  try {
    return localStorage.getItem(key(sid)) ?? '';
  } catch {
    return '';
  }
}
export function saveDraft(sid: string | null, text: string) {
  try {
    if (text) localStorage.setItem(key(sid), text.slice(0, 20000));
    else localStorage.removeItem(key(sid));
  } catch {
    /* ignore */
  }
}
