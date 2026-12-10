import { FileText, Library, Loader2, Mic, Paperclip, Send, Sprout, Square, Upload as UploadIcon, Volume2, VolumeX, X } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { ATTACH_ACCEPT, prettySize, type Attachment } from '@/api/attachHooks';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/cn';
import type { RecState } from '@/lib/voice';
import { LibraryPicker } from './LibraryPicker';
import { sharedAttachment } from './libraryItems';
import { atQuery, withoutAt, type Tag } from './tags';

// Mirrors chat.py's `_dispatch` (routing/skill commands) and chat_cards.py's USAGE (card commands). Keep in sync if
// either changes; this is a static hint list for the composer, not a source of truth the backend reads.
const SLASH_COMMANDS: { cmd: string; hint: string }[] = [
  { cmd: '/task', hint: 'start a task, e.g. /task build a todo app' },
  { cmd: '/search', hint: 'web search' },
  { cmd: '/browse', hint: 'send the browser agent to do something' },
  { cmd: '/stock', hint: 'full review of an Indian stock, e.g. /stock Reliance' },
  { cmd: '/study', hint: 'research a subject and write a study course, e.g. /study Docker networking' },
  { cmd: '/research', hint: 'deep cited research on any topic, e.g. /research the EV battery market in India' },
  { cmd: '/blog', hint: 'research and author a technical blog post, e.g. /blog Kafka' },
  { cmd: '/thread', hint: 'keep a note, link or goal as a thread; /thread alone lists them, /thread T-12 opens one' },
  { cmd: '/skills', hint: 'list skills' },
  { cmd: '/skill', hint: 'view, add or edit a skill' },
  { cmd: '/team', hint: 'a team of agents works on it together, e.g. /team brainstorm ideas for a side project' },
  { cmd: '/agent', hint: 'list, create, edit or restore agents, e.g. /agent new a sceptical reviewer' },
  { cmd: '/mail', hint: 'search mail, e.g. /mail from:boss' },
  { cmd: '/agenda', hint: "today's and tomorrow's calendar" },
];

export interface Upload {
  key: string;
  name: string;
}

interface Props {
  text: string;
  onText: (t: string) => void;
  onSubmit: (t: string) => void;
  streaming: boolean;
  onStop: () => void;
  rec: RecState;
  onMic: () => void;
  placeholder: string;
  files: Attachment[];
  uploads: Upload[];
  onFiles: (f: File[]) => void;
  onRemoveFile: (a: Attachment) => void;
  speak: boolean;
  onSpeak: (v: boolean) => void;
  /** The chat items from Kai's library are attached to; null starts a new chat. */
  sessionId?: string | null;
  /** Called with the chat id after a library item was attached (a new id when there was no chat yet). */
  onShared?: (sid: string) => void;
  /** PG-02: the agent or skill this message is for (kept until removed), who may be tagged by typing @, and how to set it. All optional. */
  tag?: Tag | null;
  onTag?: (t: Tag | null) => void;
  targets?: { kind: Tag['kind']; name: string; description?: string }[];
}

/** One card: attachment chips on top, a full-width auto-growing text area, one toolbar underneath. Nothing is clipped. */
export function Composer(p: Props) {
  const ta = useRef<HTMLTextAreaElement>(null);
  const pick = useRef<HTMLInputElement>(null);
  const [active, setActive] = useState(0);
  const [dismissed, setDismissed] = useState(false);
  const [attachOpen, setAttachOpen] = useState(false);
  const [libraryOpen, setLibraryOpen] = useState(false);
  const attachWrap = useRef<HTMLDivElement>(null);
  const attachMenu = useRef<HTMLDivElement>(null);
  const closeAttach = () => {
    setAttachOpen(false);
    attachWrap.current?.querySelector<HTMLButtonElement>('button[aria-haspopup]')?.focus();
  };

  // The attach menu: focus its first item on open, close on an outside click.
  useEffect(() => {
    if (!attachOpen) return;
    attachMenu.current?.querySelector<HTMLButtonElement>('[role="menuitem"]')?.focus();
    const onDown = (e: MouseEvent) => {
      const t = e.target as Node;
      if (!attachWrap.current?.contains(t)) setAttachOpen(false);
    };
    document.addEventListener('mousedown', onDown);
    return () => document.removeEventListener('mousedown', onDown);
  }, [attachOpen]);

  useEffect(() => {
    const el = ta.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 200)}px`;
  }, [p.text]);

  // Only while still typing the command word itself (no space yet) - once there's a space the rest is the argument.
  const slashMatch = /^\/([a-z]*)$/i.exec(p.text);
  const matches = slashMatch ? SLASH_COMMANDS.filter((c) => c.cmd.slice(1).startsWith((slashMatch[1] ?? '').toLowerCase())) : [];
  const menuOpen = matches.length > 0 && !dismissed;
  useEffect(() => {
    setActive(0);
    setDismissed(false);
  }, [p.text]);

  const atQ = p.onTag ? atQuery(p.text) : null;
  const atList = atQ === null ? [] : (p.targets ?? []).filter((t) => t.name.toLowerCase().includes(atQ)).slice(0, 8);
  const atOpen = atList.length > 0 && !dismissed;
  const anyMenu = menuOpen || atOpen;
  const chooseTag = (t: { kind: Tag['kind']; name: string }) => {
    p.onTag?.({ kind: t.kind, name: t.name });
    p.onText(withoutAt(p.text));
    ta.current?.focus();
  };
  const chooseCommand = (cmd: string) => {
    p.onText(`${cmd} `);
    ta.current?.focus();
  };

  const canSend = !!p.text.trim();
  return (
    <div className="glass border-t border-line/70 px-3 pt-3 pb-3 sm:px-6 pb-[max(0.75rem,env(safe-area-inset-bottom))]">
      <div className="mx-auto max-w-4xl w-full">
        <div className="@container surface-native relative min-w-0 rounded-2xl border border-line bg-panel/95 p-2.5 shadow-md transition-[border-color,box-shadow] duration-150 focus-within:border-accent/70 focus-within:ring-2 focus-within:ring-accent/20 focus-within:shadow-[0_8px_30px_-8px_var(--color-accent-glow)] sm:p-3">
          {menuOpen && (
            <ul
              id="slash-menu"
              role="listbox"
              aria-label="Slash commands"
              className="glass surface-native absolute bottom-full left-0 z-10 mb-2 max-h-56 w-full max-w-sm overflow-y-auto rounded-xl border border-line py-1 shadow-xl"
            >
              {matches.map((c, i) => (
                <li key={c.cmd}>
                  <button
                    type="button"
                    role="option"
                    aria-selected={i === active}
                    aria-label={`${c.cmd} — ${c.hint}`}
                    className={cn('flex w-full items-center gap-2.5 px-3 py-1.5 text-left text-sm transition-colors', i === active ? 'bg-accent-subtle text-fg' : 'hover:bg-fg/[0.05]')}
                    onMouseEnter={() => setActive(i)}
                    onClick={() => chooseCommand(c.cmd)}
                  >
                    <span className="font-mono text-xs font-semibold text-accent">{c.cmd}</span>
                    <span className="truncate text-xs text-muted">{c.hint}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
          {atOpen && (
            <ul id="at-menu" role="listbox" aria-label="Agents and skills" className="glass surface-native absolute bottom-full left-0 z-10 mb-2 max-h-56 w-full max-w-sm overflow-y-auto rounded-xl border border-line py-1 shadow-xl">
              {atList.map((t, i) => (
                <li key={`${t.kind}:${t.name}`}>
                  <button type="button" role="option" aria-selected={i === active} aria-label={`${t.kind} ${t.name}`}
                    className={cn('flex w-full items-center gap-2.5 px-3 py-1.5 text-left text-sm transition-colors', i === active ? 'bg-accent-subtle text-fg' : 'hover:bg-fg/[0.05]')}
                    onMouseEnter={() => setActive(i)} onClick={() => chooseTag(t)}>
                    <Sprout size={13} className="shrink-0 text-accent" aria-hidden />
                    <span className="text-xs font-semibold text-accent">{t.name}</span>
                    <span className="shrink-0 text-xs text-muted">{t.kind}</span>
                    <span className="truncate text-xs text-muted">{t.description}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
          {p.tag && (
            <div className="mb-2 flex flex-wrap gap-1.5 px-1 pt-1" aria-label="Tagged">
              <span className="flex items-center gap-1.5 rounded-full border border-accent/40 bg-accent-subtle px-2.5 py-0.5 text-xs text-accent">
                <Sprout size={13} aria-hidden /> <span className="font-medium">{p.tag.name}</span> <span className="text-muted">{p.tag.kind}</span>
                <button type="button" aria-label={`Remove tag ${p.tag.name}`} className="cursor-pointer text-muted hover:text-bad" onClick={() => p.onTag?.(null)}><X size={12} /></button>
              </span>
            </div>
          )}
          {(p.files.length > 0 || p.uploads.length > 0) && (
            <ul aria-label="Attached files" className="mb-2 flex flex-wrap gap-1.5 px-1 pt-1">
              {p.files.map((a) => {
                const shared = sharedAttachment(a.name);
                const Icon = shared?.icon ?? FileText;
                return (
                <li key={a.id} data-kind={shared?.kind ?? 'file'} className="flex max-w-full items-center gap-1.5 rounded-lg border border-line bg-panel px-2.5 py-1 text-xs shadow-2xs">
                  <Icon size={13} className="shrink-0 text-accent" aria-hidden />
                  {shared && <span className="shrink-0 text-muted">{shared.label}</span>}
                  <span className="truncate font-medium" title={a.name}>{shared ? shared.title : a.name}</span>
                  {!shared && <span className="shrink-0 text-muted">{a.pages ? `${a.pages} p` : prettySize(a.size)}</span>}
                  <button type="button" aria-label={`Remove ${a.name}`} className="shrink-0 cursor-pointer text-muted hover:text-bad transition-colors" onClick={() => p.onRemoveFile(a)}>
                    <X size={13} />
                  </button>
                </li>
                );
              })}
              {p.uploads.map((u) => (
                <li key={u.key} role="status" className="flex items-center gap-1.5 rounded-lg border border-dashed border-line px-2.5 py-1 text-xs text-muted">
                  <Loader2 size={13} className="animate-spin" aria-hidden /> Reading {u.name}…
                </li>
              ))}
            </ul>
          )}
          <textarea
            ref={ta}
            aria-label="Message"
            rows={1}
            value={p.text}
            placeholder={p.tag ? `Message ${p.tag.name}, or type @ to tag another…` : p.placeholder}
            className="block max-h-[220px] min-h-[46px] w-full resize-none bg-transparent px-2 pt-1 pb-2 text-[15px] leading-relaxed text-fg outline-none placeholder:text-muted/80"
            onChange={(e) => p.onText(e.target.value)}
            role={anyMenu ? 'combobox' : undefined}
            aria-expanded={anyMenu ? true : undefined}
            aria-controls={menuOpen ? 'slash-menu' : atOpen ? 'at-menu' : undefined}
            onKeyDown={(e) => {
              const count = menuOpen ? matches.length : atList.length;
              if (anyMenu && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) {
                e.preventDefault();
                setActive((i) => (e.key === 'ArrowDown' ? (i + 1) % count : (i - 1 + count) % count));
              } else if (anyMenu && (e.key === 'Enter' || e.key === 'Tab') && !e.nativeEvent.isComposing) {
                e.preventDefault();
                if (menuOpen) {
                  const chosen = matches[active];
                  if (chosen) chooseCommand(chosen.cmd);
                } else {
                  const t = atList[active];
                  if (t) chooseTag(t);
                }
              } else if (anyMenu && e.key === 'Escape') {
                e.preventDefault();
                setDismissed(true);
              } else if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                p.onSubmit(p.text);
              } else if (e.key === 'Escape' && p.streaming) p.onStop();
            }}
            onPaste={(e) => {
              const fs = [...e.clipboardData.files];
              if (fs.length) {
                e.preventDefault();
                p.onFiles(fs);
              }
            }}
          />
          <div data-testid="composer-footer" className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1.5 pt-1">
            <div className="flex shrink-0 items-center gap-1">
              <input
                ref={pick}
                type="file"
                multiple
                hidden
                accept={ATTACH_ACCEPT}
                aria-label="Choose files to attach"
                onChange={(e) => {
                  p.onFiles([...(e.target.files ?? [])]);
                  e.target.value = '';
                }}
              />
              <div className="relative" ref={attachWrap}>
                <Button
                  size="icon"
                  variant="ghost"
                  aria-label="Attach"
                  aria-haspopup="menu"
                  aria-expanded={attachOpen}
                  aria-controls={attachOpen ? 'attach-menu' : undefined}
                  title="Attach files, or research, courses, posts and notes from Kai"
                  onClick={() => setAttachOpen((v) => !v)}
                  className={cn('h-8 w-8 rounded-lg text-muted hover:text-fg hover:bg-fg/5', attachOpen ? 'bg-fg/5 text-fg' : '')}
                >
                  <Paperclip size={16} />
                </Button>
                {attachOpen && (
                  <div
                    ref={attachMenu}
                    id="attach-menu"
                    role="menu"
                    aria-label="Attach"
                    className="absolute bottom-full left-0 z-20 mb-2 w-52 rounded-xl border border-line bg-panel py-1 shadow-lg"
                    onKeyDown={(e) => {
                      const items = [...(attachMenu.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]') ?? [])];
                      const i = items.indexOf(document.activeElement as HTMLButtonElement);
                      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
                        e.preventDefault();
                        items[(i + (e.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length]?.focus();
                      } else if (e.key === 'Escape' || e.key === 'Tab') {
                        if (e.key === 'Escape') e.preventDefault();
                        closeAttach();
                      }
                    }}
                  >
                    <button
                      type="button"
                      role="menuitem"
                      className="flex w-full cursor-pointer items-center gap-2 px-3 py-1.5 text-left text-sm hover:bg-accent/10 focus:bg-accent/15 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent"
                      title="PDF, Word, Excel, text… read on this PC"
                      onClick={() => {
                        setAttachOpen(false);
                        pick.current?.click();
                      }}
                    >
                      <UploadIcon size={14} className="text-muted" aria-hidden /> Upload files…
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      className="flex w-full cursor-pointer items-center gap-2 px-3 py-1.5 text-left text-sm hover:bg-accent/10 focus:bg-accent/15 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent"
                      title="Research reports, study courses, blog posts and notes"
                      onClick={() => {
                        setAttachOpen(false);
                        setLibraryOpen(true);
                      }}
                    >
                      <Library size={14} className="text-muted" aria-hidden /> From Kai…
                    </button>
                  </div>
                )}
              </div>
              {libraryOpen && (
                <LibraryPicker
                  open={libraryOpen}
                  onOpenChange={(v) => {
                    setLibraryOpen(v);
                    if (!v) ta.current?.focus();
                  }}
                  sessionId={p.sessionId ?? null}
                  onShared={p.onShared}
                />
              )}
              <Button
                size="icon"
                variant={p.rec === 'recording' ? 'danger' : 'ghost'}
                aria-label={p.rec === 'recording' ? 'Stop recording' : p.rec === 'processing' ? 'Transcribing' : 'Talk to Kai'}
                title={p.rec === 'processing' ? 'Transcribing…' : p.rec === 'recording' ? 'Listening… click to stop' : 'Talk to Kai'}
                disabled={p.rec === 'processing'}
                onClick={p.onMic}
                className={cn(
                  'h-8 rounded-lg text-muted hover:text-fg hover:bg-fg/5',
                  p.rec === 'recording' ? 'w-auto px-2.5 gap-1.5 bg-bad/15 text-bad-fg animate-pulse' : 'w-8',
                )}
              >
                {p.rec === 'processing' ? (
                  <Loader2 size={15} className="animate-spin" />
                ) : p.rec === 'recording' ? (
                  <>
                    <Square size={12} className="fill-current" />
                    <span className="text-xs font-medium">Listening…</span>
                  </>
                ) : (
                  <Mic size={16} />
                )}
              </Button>
              <Button size="icon" variant="ghost" role="switch" aria-checked={p.speak} aria-label="Speak replies" title={p.speak ? 'Replies are spoken. Click to mute' : 'Speak replies aloud'} onClick={() => p.onSpeak(!p.speak)} className={cn('h-8 w-8 rounded-lg text-muted hover:text-fg hover:bg-fg/5', p.speak ? 'text-accent bg-accent/10' : '')}>
                {p.speak ? <Volume2 size={16} className="text-accent" /> : <VolumeX size={16} />}
              </Button>
            </div>
            <div className="ml-auto flex min-w-0 shrink-0 items-center gap-2.5">
              <span data-testid="composer-hint" className="hidden min-w-0 truncate whitespace-nowrap text-xs text-muted/80 select-none @lg:inline-block">Enter to send · Shift+Enter new line</span>
              {p.streaming ? (
                <Button size="sm" variant="danger" onClick={p.onStop} aria-label="Stop" className="h-8 min-w-[4.5rem] shrink-0 whitespace-nowrap rounded-xl px-3 text-xs font-medium">
                  <Square size={13} className="mr-1 fill-current" /> Stop
                </Button>
              ) : (
                <Button type="button" size="sm" variant="primary" disabled={!canSend} aria-label="Send" onClick={() => p.onSubmit(p.text)} className={cn('h-8 min-w-[4.5rem] shrink-0 whitespace-nowrap justify-center rounded-xl px-3.5 text-xs font-medium flex items-center gap-1.5 transition-all shadow-xs', canSend ? 'bg-accent text-accent-fg hover:brightness-110 active:scale-95 cursor-pointer shadow-sm' : 'opacity-40 pointer-events-none')}>
                  <Send size={13} />
                  <span>Send</span>
                </Button>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
