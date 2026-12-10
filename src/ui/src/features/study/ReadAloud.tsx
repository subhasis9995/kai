import { Link } from '@tanstack/react-router';
import { Headphones, Pause, Play, Square } from 'lucide-react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { fetchNarration, useNarrationStatus } from '@/api/studyHooks';
import { cn } from '@/lib/cn';
import { detectLang, naturalFor } from '@/lib/voice';
import { useUi } from '@/store/ui';
import { Instructor } from './instructor';

const KEY = 'kai.study.listen';
interface Prefs {
  auto: boolean;
} // the voice and speed are global: Settings > Voice
const DEFAULT: Prefs = { auto: true };

function load(): Prefs {
  try {
    const p = JSON.parse(localStorage.getItem(KEY) ?? '{}') as Partial<Prefs>;
    return { auto: p.auto !== false };
  } catch {
    return DEFAULT;
  }
}

/** "Listen" - an instructor reads the open lesson aloud: the text as written, diagrams / pictures / code explained in plain words. */
export function ReadAloud(p: {
  courseId: string;
  lessonId: string;
  sectionIds: string[];
  cur: number;
  variantOf: (sectionId: string) => 'original' | 'simple' | 'example';
  /** Move the reader to a section (page turn in pages mode, scroll in scroll mode). */
  onSection: (idx: number) => void;
}) {
  const { courseId, lessonId, sectionIds, cur, variantOf, onSection } = p;
  const status = useNarrationStatus();
  const [prefs, setPrefs] = useState<Prefs>(load);
  const voice = useUi((u) => u.voice); // one voice and speed for the whole app
  const setVoice = useUi((u) => u.setVoice);
  const voiceRef = useRef(voice);
  voiceRef.current = voice;
  const [state, setState] = useState<'idle' | 'playing' | 'paused'>('idle');
  const [note, setNote] = useState('');
  const [open, setOpen] = useState(false);
  const ins = useMemo(() => new Instructor(), []);
  const prefsRef = useRef(prefs);
  prefsRef.current = prefs;
  const at = useRef(-1); // section being read; -1 = not reading
  const cache = useRef(new Map<string, Awaited<ReturnType<typeof fetchNarration>>>());

  const save = (n: Partial<Prefs>) => {
    const next = { ...prefsRef.current, ...n };
    setPrefs(next);
    try {
      localStorage.setItem(KEY, JSON.stringify(next));
    } catch {
      /* fine */
    }
  };

  const script = useCallback(
    async (idx: number) => {
      const v = variantOf(sectionIds[idx]!);
      const k = `${lessonId}|${v}`;
      let n = cache.current.get(k);
      if (!n) {
        n = await fetchNarration(courseId, lessonId, v);
        cache.current.set(k, n);
      }
      return n.sections.find((s) => s.id === sectionIds[idx])?.chunks ?? [];
    },
    [courseId, lessonId, sectionIds, variantOf],
  );

  const stop = useCallback(() => {
    at.current = -1;
    ins.stop();
    setState('idle');
  }, [ins]);

  const readFrom = useCallback(
    async (idx: number) => {
      at.current = idx;
      setState('playing');
      try {
        const chunks = await script(idx);
        const vp = voiceRef.current;
        const choice = vp.id === 'device' ? 'device' : naturalFor(vp, detectLang(chunks.join(' ')));
        const done = await ins.read(chunks, choice, vp.rate, {
          ...(vp.deviceName ? { deviceName: vp.deviceName } : {}),
          onFallback: () => setNote('The natural voice is not reachable, so this computer’s voice is reading instead.'),
        });
        if (!done || at.current !== idx) return; // stopped or moved by the user
        if (prefsRef.current.auto && idx < sectionIds.length - 1) {
          onSection(idx + 1);
          await readFrom(idx + 1);
        } else stop();
      } catch (e) {
        setNote(e instanceof Error ? e.message : 'Could not read this aloud.');
        stop();
      }
    },
    [ins, script, sectionIds.length, onSection, stop],
  );

  // The learner turned the page while listening: carry on from the page they chose.
  useEffect(() => {
    if (at.current >= 0 && at.current !== cur) void readFrom(cur);
  }, [cur]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => ins.stop(), [ins]);
  useEffect(() => stop(), [lessonId]); // eslint-disable-line react-hooks/exhaustive-deps

  const toggle = () => {
    if (state === 'idle') {
      setNote('');
      setOpen(true);
      void readFrom(cur);
    } else if (state === 'playing') {
      ins.pause();
      setState('paused');
    } else {
      ins.resume();
      setState('playing');
    }
  };
  const naturalOff = status.data && !status.data.natural;

  return (
    <div className="flex flex-wrap items-center gap-2" data-testid="read-aloud">
      <button
        type="button"
        onClick={toggle}
        aria-pressed={state === 'playing'}
        className={cn(
          'flex shrink-0 cursor-pointer items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors',
          state === 'idle' ? 'border-line bg-panel text-muted hover:border-accent/50 hover:text-fg' : 'border-accent bg-accent/10 text-accent',
        )}
        title="Have an instructor read this lesson aloud"
      >
        {state === 'idle' ? <Headphones size={14} /> : state === 'playing' ? <Pause size={14} /> : <Play size={14} />}
        {state === 'idle' ? 'Listen' : state === 'playing' ? 'Pause' : 'Resume'}
      </button>
      {state !== 'idle' && (
        <button
          type="button"
          aria-label="Stop listening"
          onClick={stop}
          className="grid h-7 w-7 cursor-pointer place-items-center rounded-lg border border-line bg-panel text-muted hover:text-fg"
        >
          <Square size={12} />
        </button>
      )}
      {(open || state !== 'idle') && (
        <div className="flex flex-wrap items-center gap-2 text-xs text-muted" role="group" aria-label="Listening options">
          <label className="flex items-center gap-1">
            Speed
            <select
              value={String(voice.rate)}
              onChange={(e) => setVoice({ ...voice, rate: Number(e.target.value) })}
              className="rounded-md border border-line bg-panel px-1.5 py-0.5 text-fg"
            >
              {[...new Set([0.7, 0.8, 0.9, 1, 1.1, 1.25, 1.4, 1.6, voice.rate])]
                .sort((a, b) => a - b)
                .map((r) => (
                  <option key={r} value={r}>
                    {r}×
                  </option>
                ))}
            </select>
          </label>
          <span>
            Voice:{' '}
            <Link to="/settings/voice" className="text-accent">
              Settings &gt; Voice
            </Link>
          </span>
          <label className="flex cursor-pointer items-center gap-1">
            <input type="checkbox" checked={prefs.auto} onChange={(e) => save({ auto: e.target.checked })} /> Keep going to the next page
          </label>
        </div>
      )}
      {(note || (open && naturalOff && voice.id !== 'device')) && (
        <p className="basis-full text-xs text-warn" role="status">
          {note || 'The natural Indian voice is not installed here, so this computer’s voice will read. See Settings > Voice.'}
        </p>
      )}
    </div>
  );
}
