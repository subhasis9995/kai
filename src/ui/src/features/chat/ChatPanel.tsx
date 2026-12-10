import { ArrowDown, ArrowUp, PanelLeftClose, PanelLeftOpen, Paperclip, Plus, X } from 'lucide-react';
import { useCallback, useEffect, useMemo, useReducer, useRef, useState, type ReactNode } from 'react';
import { checkFile, useAttachments, useRemoveAttachment, useUploadAttachment } from '@/api/attachHooks';
import { errorMessage, post } from '@/api/client';
import { useVoiceDownload, useVoiceStatus } from '@/api/hooks';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/cn';
import { Markdown } from '@/lib/markdown';
import { WorkCard } from '@/features/work/WorkCard';
import { Recorder, Speaker, type RecState } from '@/lib/voice';
import { useUi } from '@/store/ui';
import { useGarden } from '@/api/gardenHooks';
import { Composer, type Upload } from './Composer';
import { TagChip } from './TagChip';
import { atQuery, parseTagged, withTag, type Tag } from './tags';
import { loadDraft, saveDraft } from './draft';
import { LiveStep } from './LiveStep';
import { MessageBubble } from './MessageBubble';
import { AnswerSend } from './answer/AnswerView';
import { initialQueue, queueReducer } from './queue';
import { useChat } from './useChat';

interface Props {
  sessionId: string | null;
  onSession?: (id: string) => void;
  placeholder?: string;
  welcome?: { title: string; hint: string; chips: string[] };
  className?: string;
  sidebarOpen?: boolean;
  onToggleSidebar?: () => void;
  onNewChat?: () => void;
  /** Replaces the big welcome block in an empty chat (the study reader shows a short hint instead). */
  emptyState?: ReactNode;
}

export interface WelcomeCategory {
  label: string;
  icon: string;
  prompts: string[];
}

export const DEFAULT_WELCOME_CATEGORIES: WelcomeCategory[] = [
  {
    label: 'Email Copilot',
    icon: '✉️',
    prompts: [
      'Is there any email that needs my attention today?',
      'Find emails on project roadmap and summarize',
      'Draft a reply about the meeting',
    ],
  },
  {
    label: 'Web & Research',
    icon: '🌐',
    prompts: [
      '/search latest stable python version',
      'What can you do?',
    ],
  },
  {
    label: 'Computer & Terminal',
    icon: '💻',
    prompts: [
      "What's running right now?",
      'Run tests in the workspace',
    ],
  },
  {
    label: 'Routines & Daily Habits',
    icon: '⚡',
    prompts: [
      '/routine Every morning at 8 AM display a tech joke on my screen',
      '/routine Send daily 9 AM AI news digest to my email',
    ],
  },
];

const DEFAULT_WELCOME = {
  title: 'How can I help you today?',
  hint: 'I am your autonomous co-worker. Ask questions, check emails, delegate web or terminal tasks, or schedule routines.',
  chips: [
    'What can you do?',
    'Is there any email that needs my attention today?',
    '/search latest stable python version',
    "What's running right now?",
    '/routine Every morning at 8 AM display a tech joke on my screen',
  ],
};

export function ChatPanel({ sessionId, onSession, placeholder, welcome = DEFAULT_WELCOME, className, sidebarOpen, onToggleSidebar, onNewChat, emptyState }: Props) {
  const speakReplies = useUi((s) => s.speakReplies);
  const setSpeakReplies = useUi((s) => s.setSpeakReplies);
  const toast = useUi((s) => s.toast);
  const speaker = useMemo(() => new Speaker({ voice: () => useUi.getState().voice, onNoVoice: () => toast({ title: 'No Bengali voice installed', body: 'Add one in Windows Settings > Time & language > Speech to hear Bengali replies.', kind: 'info' }) }), [toast]);
  const voiceNext = useRef(false);
  const speakRef = useRef(speakReplies);
  speakRef.current = speakReplies;

  const [localSid, setLocalSid] = useState<string | null>(null);   // a chat created by attaching a file before the first message
  const activeSid = sessionId ?? localSid;
  const chat = useChat(activeSid, {
    onSession,
    onFinal: (m) => {
      if ((speakRef.current || voiceNext.current) && m.kind === 'text') speaker.speak(m.content);
      voiceNext.current = false;
    },
  });
  const [text, setText] = useState(() => loadDraft(sessionId));
  const [tag, setTag] = useState<Tag | null>(null);   // PG-02: stays on for follow-ups until removed
  const pendingTag = useUi((s) => s.pendingTag);
  const setPendingTag = useUi((s) => s.setPendingTag);
  useEffect(() => {
    if (pendingTag) {
      setTag(pendingTag);
      setPendingTag(null);
    }
  }, [pendingTag, setPendingTag]);
  const garden = useGarden(atQuery(text) !== null);   // only asked for once you type @
  const targets = useMemo(() => [...(garden.data?.agents ?? []), ...(garden.data?.skills ?? [])].filter((i) => i.status === 'active').map((i) => ({ kind: i.kind, name: i.name, description: i.description })), [garden.data]);
  const files = useAttachments(activeSid);
  const upload = useUploadAttachment();
  const removeFile = useRemoveAttachment();
  const [uploads, setUploads] = useState<Upload[]>([]);
  const [dragging, setDragging] = useState(false);
  const [queue, qdispatch] = useReducer(queueReducer, initialQueue);
  const [rec, setRec] = useState<RecState>('idle');
  const [micError, setMicError] = useState<{ message: string; hint?: string; needsModel: boolean } | null>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const [stick, setStick] = useState(true);

  useEffect(() => saveDraft(sessionId, text), [sessionId, text]);

  const attach = useCallback(
    async (list: File[]) => {
      if (!list.length) return;
      let sid = activeSid;
      try {
        if (!sid) {
          sid = (await post<{ id: string }>('/api/chat/sessions')).id;   // the first file starts the chat
          setLocalSid(sid);
          onSession?.(sid);
        }
      } catch (e) {
        toast({ title: 'Could not start a chat', body: errorMessage(e), kind: 'error' });
        return;
      }
      for (const f of list) {
        const bad = checkFile(f);
        if (bad) {
          toast({ title: 'Not attached', body: bad, kind: 'error' });
          continue;
        }
        const key = `${f.name}-${f.size}-${Math.random().toString(36).slice(2, 7)}`;
        setUploads((u) => [...u, { key, name: f.name }]);
        try {
          const a = await upload.mutateAsync({ sid, file: f });
          if (a.duplicate) toast({ title: 'Already attached', body: f.name, kind: 'info' });
        } catch (e) {
          toast({ title: `Could not read ${f.name}`, body: errorMessage(e), kind: 'error' });
        } finally {
          setUploads((u) => u.filter((x) => x.key !== key));
        }
      }
    },
    [activeSid, onSession, toast, upload],
  );   // an unsent draft survives navigation and restarts

  const submit = useCallback(
    (t: string) => {
      speaker.cancel();
      const typed = t.trim();
      if (!typed) return;
      const v = withTag(tag, typed);
      if (chat.streaming || (queue.items.length > 0 && !queue.paused)) {   // a reply is running: queue the follow-up, keep typing
        qdispatch({ type: 'add', text: v });
        setText('');
        return;
      }
      if (chat.send(v)) setText('');
    },
    [chat, speaker, queue, tag],
  );
  // Run queued follow-ups in order once the current reply is done (Stop pauses them).
  useEffect(() => {
    if (chat.streaming || queue.paused || !queue.items.length) return;
    if (chat.send(queue.items[0]!.text)) qdispatch({ type: 'shift' });
  }, [chat, queue]);
  const stopAll = useCallback(() => {
    chat.stop();
    qdispatch({ type: 'pause' });      // Stop pauses the queue; delegated tasks are not cancelled
  }, [chat]);

  // One Recorder for the component's lifetime: it owns the microphone stream, so it must not be re-created on re-render.
  const [recorder] = useState(
    () =>
      new Recorder({
        autoStop: false,
        onState: setRec,
        onText: (d) => {
          const spoken = (d.text || '').trim();
          if (!spoken) return;
          setText((prev) => (prev.trim() ? `${prev.trimEnd()} ${spoken}` : spoken));
        },
        onError: (e) => setMicError({ message: e.message, hint: e.hint, needsModel: e.code === 'VALIDATION' && /download/i.test(e.hint ?? '') }),
      }),
  );
  useEffect(() => () => recorder.stop(), [recorder]);
  useEffect(() => () => speaker.cancel(), [speaker]);

  const onMic = () => {
    speaker.cancel(); // barge-in
    setMicError(null);
    if (rec === 'recording') recorder.stop();
    else if (rec === 'idle') recorder.start().catch((e: Error) => setMicError({ message: e.message || 'Could not open the microphone.', needsModel: false }));
  };

  const msgs = chat.data?.messages ?? [];
  const tasks = chat.data?.tasks ?? {};
  useEffect(() => {
    if (stick) listRef.current?.scrollTo({ top: listRef.current.scrollHeight });
  }, [msgs.length, chat.partial, chat.status, chat.pending, stick]);

  const empty = msgs.length === 0 && !chat.pending && !chat.streaming;
  const attached = files.data ?? [];
  const shown = attached.length
    ? { title: `Ask about ${attached.length === 1 ? attached[0]!.name : `${attached.length} files`}`, hint: 'Answers come from the file text, read and searched on this PC. Nothing is uploaded.', chips: ['Summarize this in 5 bullet points', 'List every date, amount and deadline', 'What action does this need from me?'] }
    : welcome;
  return (
    <section
      className={cn('relative flex h-full min-h-0 flex-col', className)}
      aria-label="Chat"
      onDragOver={(e) => {
        if (e.dataTransfer.types.includes('Files')) {
          e.preventDefault();
          setDragging(true);
        }
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragging(false);
      }}
      onDrop={(e) => {
        e.preventDefault();
        setDragging(false);
        void attach([...e.dataTransfer.files]);
      }}
    >
      {dragging && (
        <div className="pointer-events-none absolute inset-2 z-20 grid place-items-center rounded-2xl border-2 border-dashed border-accent bg-bg/85 text-center" aria-hidden>
          <div>
            <Paperclip className="mx-auto text-accent" />
            <div className="mt-1 font-medium">Drop files to chat with them</div>
            <div className="text-xs text-muted">PDF, Word, Excel, PowerPoint, text. Stays on this PC.</div>
          </div>
        </div>
      )}

      {/* Top Chat Header Bar */}
      <header className="flex h-12 shrink-0 items-center justify-between border-b border-line/60 bg-panel/40 px-3 sm:px-4 z-10 select-none">
        <div className="flex items-center gap-2 min-w-0">
          {onToggleSidebar && (
            <Button
              size="icon"
              variant="ghost"
              onClick={onToggleSidebar}
              title={sidebarOpen ? 'Collapse chat sidebar (Ctrl+Shift+S)' : 'Expand chat sidebar (Ctrl+Shift+S)'}
              aria-label={sidebarOpen ? 'Collapse chat sidebar' : 'Expand chat sidebar'}
              className="h-8 w-8 text-muted hover:text-fg rounded-lg cursor-pointer"
            >
              {sidebarOpen ? <PanelLeftClose size={17} /> : <PanelLeftOpen size={17} />}
            </Button>
          )}
          {onNewChat && !sidebarOpen && (
            <Button
              size="icon"
              variant="ghost"
              onClick={onNewChat}
              title="New chat"
              aria-label="New chat"
              className="h-8 w-8 text-muted hover:text-fg rounded-lg cursor-pointer"
            >
              <Plus size={17} />
            </Button>
          )}
          <div className="flex items-center gap-2 truncate">
            <span className="font-semibold text-sm truncate text-fg">
              {chat.data?.session?.title || (empty ? 'Kai Assistant' : 'Chat')}
            </span>
            {chat.streaming ? (
              <span className="inline-flex items-center gap-1.5 rounded-full bg-accent/10 px-2 py-0.5 text-xs font-medium text-accent">
                <span className="h-1.5 w-1.5 rounded-full bg-accent motion-safe:animate-pulse" />
                Responding…
              </span>
            ) : empty ? (
              <span className="inline-flex items-center gap-1 rounded-full bg-ok/10 px-2 py-0.5 text-xs font-medium text-ok">
                <span className="h-1.5 w-1.5 rounded-full bg-ok" />
                Ready
              </span>
            ) : null}
          </div>
        </div>
        <div className="flex items-center gap-1.5">
          {onNewChat && (
            <Button
              size="sm"
              variant="ghost"
              onClick={onNewChat}
              className="hidden sm:inline-flex h-8 gap-1.5 rounded-lg text-xs font-medium text-muted hover:text-fg cursor-pointer"
            >
              <Plus size={14} />
              <span>New chat</span>
            </Button>
          )}
        </div>
      </header>

      <div
        ref={listRef}
        role="log"
        aria-live="polite"
        className="relative flex-1 overflow-auto p-4 sm:p-6"
        onScroll={(e) => {
          const el = e.currentTarget;
          setStick(el.scrollHeight - el.scrollTop - el.clientHeight < 60);
        }}
      >
        <div className="mx-auto w-full max-w-[46rem] space-y-5">
          {empty && emptyState}
          {empty && !emptyState && (
            <div className="mx-auto my-auto max-w-3xl px-4 py-6 sm:py-10 text-center">
              <div className="inline-flex h-14 w-14 items-center justify-center rounded-2xl bg-accent text-2xl font-bold text-accent-fg ring-4 ring-accent/15 mb-4">
                K
              </div>
              <h2 className="text-2xl sm:text-3xl font-bold tracking-tight bg-gradient-to-r from-fg via-fg to-fg/75 bg-clip-text text-transparent">
                {shown.title}
              </h2>
              <p className="mt-2 text-sm text-muted max-w-lg mx-auto">{shown.hint}</p>

              <div className="mt-5 flex flex-wrap justify-center gap-2">
                {shown.chips.map((c) => (
                  <Button
                    key={c}
                    size="sm"
                    className="rounded-full border border-line bg-panel hover:bg-fg/5 hover:border-accent text-xs px-3.5 py-1.5 transition-all cursor-pointer shadow-2xs"
                    onClick={() => submit(c)}
                  >
                    {c}
                  </Button>
                ))}
              </div>

              <div className="mt-6 grid grid-cols-1 gap-3 sm:grid-cols-2 text-left">
                {DEFAULT_WELCOME_CATEGORIES.map((cat) => (
                  <div
                    key={cat.label}
                    className="group rounded-2xl border border-line/80 bg-panel/60 hover:bg-panel hover:border-accent/40 p-3.5 transition-all duration-150 shadow-2xs hover:shadow-xs"
                  >
                    <div className="flex items-center gap-2 text-xs font-semibold text-accent">
                      <span className="grid h-6 w-6 place-items-center rounded-lg bg-accent/10 text-sm">{cat.icon}</span>
                      <span>{cat.label}</span>
                    </div>
                    <div className="mt-2.5 space-y-1">
                      {cat.prompts.map((p) => (
                        <button
                          key={p}
                          type="button"
                          onClick={() => submit(p)}
                          className="flex w-full items-center gap-1.5 cursor-pointer rounded-lg px-2 py-1.5 text-xs text-muted hover:bg-accent/10 hover:text-accent text-left transition-colors truncate"
                          title={p}
                        >
                          <span className="text-accent/60 shrink-0">→</span>
                          <span className="truncate">{p}</span>
                        </button>
                      ))}
                    </div>
                  </div>
                ))}
              </div>

              <div className="mt-6 flex flex-wrap items-center justify-center gap-2 text-xs text-muted">
                <span className="font-medium text-fg/70">Slash commands:</span>
                {['/routine', '/thread', '/search', '/stock', '/study', '/research', '/blog'].map((cmd) => (
                  <button
                    key={cmd}
                    type="button"
                    onClick={() => setText(cmd + ' ')}
                    className="rounded-full border border-line bg-panel/80 px-2.5 py-1 font-mono text-xs text-accent hover:border-accent hover:bg-accent/10 transition-colors cursor-pointer"
                  >
                    {cmd}
                  </button>
                ))}
              </div>
            </div>
          )}
          <AnswerSend.Provider value={(t) => void chat.send(t)}>
            {msgs.map((m) => (
              <MessageBubble key={m.id} m={m} tasks={tasks} />
            ))}
          </AnswerSend.Provider>
          {chat.pending && !msgs.some((m) => m.client_id === chat.pending?.clientId) && (
            <div className="flex justify-end">
              <div className="max-w-[86%] whitespace-pre-wrap rounded-2xl border border-accent/15 bg-accent/10 px-3.5 py-2.5 text-fg">{(() => {
                const t = parseTagged(chat.pending.text);
                return t ? <><TagChip tag={t.tag} />{t.rest}</> : chat.pending.text;
              })()}</div>
            </div>
          )}
          {chat.streaming && (
            <div className="flex justify-start" aria-label="Kai is answering">
              <div className="max-w-full px-1 py-1">
                {chat.livePlan && !chat.partial && <WorkCard source={chat.livePlan.source} id={String(chat.livePlan.id)} />}
                {chat.partial ? <Markdown>{chat.partial}</Markdown> : <LiveStep status={chat.status} />}
              </div>
            </div>
          )}
          {chat.error && (
            <div role="alert" className="rounded-xl border border-bad/40 p-3 text-sm">
              Could not get a reply ({chat.error.message}).{' '}
              <Button size="sm" className="ml-2" onClick={() => chat.send(chat.error!.text, chat.error!.clientId)}>
                Retry
              </Button>
            </div>
          )}
        </div>
        {!stick && (
          <Button size="sm" variant="primary" className="sticky bottom-2 left-1/2 -translate-x-1/2 rounded-full shadow-md" onClick={() => setStick(true)}>
            <ArrowDown size={13} /> New messages
          </Button>
        )}
      </div>

      {micError && (
        <div role="alert" className="mx-3 mb-2 rounded-lg border border-bad/40 p-2 text-sm">
          {micError.message}
          {micError.hint && <div className="text-xs text-muted">{micError.hint}</div>}
          {micError.needsModel && <DownloadModel />}
        </div>
      )}

      {queue.items.length > 0 && (
        <div className="border-t border-line bg-panel px-3 pt-2 text-sm" aria-label="Queued messages">
          <div className="mb-1 flex items-center gap-2 text-xs text-muted">
            <span>{queue.paused ? 'Queued messages are paused' : 'Queued: sent one by one after the current reply'}</span>
            {queue.paused && (
              <Button size="sm" variant="primary" onClick={() => qdispatch({ type: 'resume' })}>
                Send queued messages
              </Button>
            )}
          </div>
          <ul className="space-y-1">
            {queue.items.map((q, i) => (
              <li key={q.id} className="flex items-center gap-1.5 rounded-lg border border-line px-2 py-1">
                <span className="min-w-0 flex-1 truncate">{q.text}</span>
                {i > 0 && (
                  <button aria-label={`Move up: ${q.text}`} className="cursor-pointer text-muted hover:text-fg" onClick={() => qdispatch({ type: 'up', id: q.id })}>
                    <ArrowUp size={13} />
                  </button>
                )}
                <button aria-label={`Remove queued: ${q.text}`} className="cursor-pointer text-muted hover:text-bad" onClick={() => qdispatch({ type: 'remove', id: q.id })}>
                  <X size={13} />
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
      <Composer
        text={text}
        onText={setText}
        onSubmit={submit}
        streaming={chat.streaming}
        onStop={stopAll}
        rec={rec}
        onMic={onMic}
        placeholder={placeholder ?? 'Message Kai…'}
        files={files.data ?? []}
        uploads={uploads}
        onFiles={(f) => void attach(f)}
        onRemoveFile={(a) => removeFile.mutate({ sid: activeSid!, id: a.id })}
        tag={tag}
        onTag={setTag}
        targets={targets}
        sessionId={activeSid}
        onShared={(sid) => {
          if (sid && sid !== activeSid) {
            setLocalSid(sid);   // the first library item started the chat, like a first file does
            onSession?.(sid);
          }
        }}
        speak={speakReplies}
        onSpeak={(v) => {
          setSpeakReplies(v);
          if (!v) speaker.cancel();
        }}
      />
    </section>
  );
}

function DownloadModel() {
  const status = useVoiceStatus();
  const dl = useVoiceDownload();
  if (status.data?.installed && !status.data.downloading) return <div className="mt-1 text-ok">Ready. Press the mic again.</div>;
  return (
    <div className="mt-2">
      <Button size="sm" disabled={dl.isPending || status.data?.downloading} onClick={() => dl.mutate(undefined)}>
        {status.data?.downloading ? 'Downloading…' : 'Download speech model'}
      </Button>
      {status.data?.error && <div className="mt-1 text-xs text-bad">Failed: {status.data.error}</div>}
    </div>
  );
}
