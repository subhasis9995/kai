import { Check, Play, Square } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useTtsVoices, useVoiceDownload, useVoiceStatus, type TtsVoice } from '@/api/hooks';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardTitle } from '@/components/ui/card';
import { Collapsible } from '@/components/ui/collapsible';
import { Skeleton } from '@/components/ui/states';
import { Switch } from '@/components/ui/switch';
import { cn } from '@/lib/cn';
import { Speaker } from '@/lib/voice';
import { useUi } from '@/store/ui';

const SAMPLE = {
  en: 'Hello, I am your assistant. This is how I will sound when I read replies to you.',
  bn: 'নমস্কার, আমি আপনার সহকারী। আমি এভাবেই আপনাকে উত্তর পড়ে শোনাব।',
};
const FEMALE_HINT = /\b(zira|hazel|susan|heera|neerja|tanishaa|aria|jenny|sonia|samantha|female|woman)\b/i;
const STT_SIZES: { id: string; label: string; hint: string }[] = [
  { id: 'tiny', label: 'Tiny', hint: 'Fastest, least accurate' },
  { id: 'base', label: 'Base', hint: 'Quick, fine for clear speech' },
  { id: 'small', label: 'Small', hint: 'Recommended balance' },
  { id: 'medium', label: 'Medium', hint: 'Most accurate, slower on CPU' },
];

function useDeviceVoices() {
  const [list, setList] = useState<SpeechSynthesisVoice[]>([]);
  useEffect(() => {
    if (typeof speechSynthesis === 'undefined') return;
    const read = () => setList(speechSynthesis.getVoices());
    read();
    speechSynthesis.addEventListener?.('voiceschanged', read);
    return () => speechSynthesis.removeEventListener?.('voiceschanged', read);
  }, []);
  return list;
}

function VoiceRow({
  v,
  selected,
  onPick,
  onPreview,
  playing,
}: {
  v: TtsVoice;
  selected: boolean;
  onPick: () => void;
  onPreview: () => void;
  playing: boolean;
}) {
  return (
    <li className={cn('flex items-center gap-2 rounded-lg border px-3 py-2 text-sm', selected ? 'border-accent bg-accent/10' : 'border-line')}>
      <button
        type="button"
        role="radio"
        aria-checked={selected}
        onClick={onPick}
        className="flex min-w-0 flex-1 cursor-pointer items-center gap-2 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
      >
        <span className="font-medium">{v.label}</span>
        <span className="truncate text-xs text-muted">{v.note}</span>
        {selected && <Check size={14} className="text-accent" aria-label="selected" />}
      </button>
      <Button size="sm" variant="ghost" aria-label={`${playing ? 'Stop' : 'Preview'} ${v.label}`} onClick={onPreview}>
        {playing ? <Square size={14} /> : <Play size={14} />}
      </Button>
    </li>
  );
}

export function VoiceSettings() {
  const v = useVoiceStatus();
  const dl = useVoiceDownload();
  const tts = useTtsVoices();
  const device = useDeviceVoices();
  const speak = useUi((s) => s.speakReplies);
  const setSpeak = useUi((s) => s.setSpeakReplies);
  const pref = useUi((s) => s.voice);
  const setVoice = useUi((s) => s.setVoice);
  const toast = useUi((s) => s.toast);
  const [playing, setPlaying] = useState<string | null>(null);
  const prev = useRef<Speaker | null>(null);
  useEffect(() => () => prev.current?.cancel(), []);

  const preview = (id: string, lang: 'en' | 'bn', deviceName?: string) => {
    prev.current?.cancel();
    if (playing === id) return setPlaying(null);
    const gender = pref.gender;
    const sp = new Speaker({
      onFallback: (why) => toast({ title: 'Natural voice not reachable', body: `Playing your computer's voice instead (${why}).`, kind: 'error' }),
      voice: () => ({ id: id.startsWith('dev:') ? 'device' : id, gender, rate: pref.rate, ...(deviceName ? { deviceName } : {}) }),
    });
    prev.current = sp;
    setPlaying(id);
    if (!sp.speak(SAMPLE[lang])) {
      setPlaying(null);
      toast({ title: 'Could not play the preview', body: 'This voice is not available right now.', kind: 'error' });
      return;
    }
    const t = setInterval(() => {
      if (!sp.busy()) {
        clearInterval(t);
        setPlaying((p) => (p === id ? null : p));
      }
    }, 400);
  };

  const groups = useMemo(() => {
    const by = (lang: 'en' | 'bn', gender: 'female' | 'male') => (tts.data?.voices ?? []).filter((x) => x.lang === lang && x.gender === gender);
    return [
      { title: 'English · women', items: by('en', 'female') },
      { title: 'English · men', items: by('en', 'male') },
      { title: 'Bengali · women', items: by('bn', 'female') },
      { title: 'Bengali · men', items: by('bn', 'male') },
    ].filter((g) => g.items.length);
  }, [tts.data]);

  if (v.isLoading) return <Skeleton variant="card" count={2} />;
  const s = v.data;
  const sizes = (s?.['sizes'] as Record<string, number> | undefined) ?? {};
  const enDevice = device.filter((d) => d.lang.toLowerCase().startsWith('en'));
  const bnDevice = device.filter((d) => d.lang.toLowerCase().startsWith('bn'));
  const natural = pref.id !== 'device';
  const chosen = natural ? (tts.data?.voices.find((x) => x.id === pref.id)?.label ?? pref.id) : (pref.deviceName ?? 'This computer (automatic)');

  return (
    <div className="space-y-4">
      <Card>
        <CardTitle>Spoken replies</CardTitle>
        <p className="mb-3 mt-1 text-xs text-muted">
          Pick the voice Kai reads with in chat and in study lessons. Press play to hear a voice before choosing it.
        </p>
        <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
          <Switch checked={speak} onCheckedChange={setSpeak} label="Speak replies" />
          <span className="text-sm text-muted">
            Now using: <b className="text-fg">{chosen}</b>
          </span>
          <label className="flex items-center gap-2 text-sm text-muted">
            Speed
            <input
              type="range"
              min={0.6}
              max={1.6}
              step={0.1}
              value={pref.rate}
              aria-label="Speaking speed"
              onChange={(e) => setVoice({ ...pref, rate: Number(e.target.value) })}
            />
            <span className="w-8 tabular-nums text-fg">{pref.rate.toFixed(1)}×</span>
          </label>
        </div>
      </Card>

      <Card>
        <div className="flex flex-wrap items-center gap-2">
          <CardTitle>Natural voices</CardTitle>
          {tts.data && <Badge tone={tts.data.available ? 'ok' : 'warn'}>{tts.data.available ? 'ready' : 'engine not installed'}</Badge>}
          <Badge tone="neutral">online</Badge>
        </div>
        <p className="mb-3 mt-1 text-xs text-muted">
          Neural voices, women and men, in English and Bengali. Nothing to download, but the text being read is sent to Microsoft&apos;s speech service, so use
          a computer voice below for anything private. If the service cannot be reached, Kai falls back to a computer voice automatically.
        </p>
        {!tts.data?.available && tts.data && (
          <p className="mb-3 text-xs text-warn">
            Install the engine once with <code>.venv\Scripts\python -m pip install edge-tts</code>, then restart Kai.
          </p>
        )}
        {tts.isLoading ? (
          <Skeleton variant="card" count={2} />
        ) : (
          <div role="radiogroup" aria-label="Natural voice" className="grid gap-4 md:grid-cols-2">
            {groups.map((g) => (
              <div key={g.title}>
                <div className="mb-1.5 text-xs font-medium text-muted">{g.title}</div>
                <ul className="space-y-1.5">
                  {g.items.map((x) => (
                    <VoiceRow
                      key={x.id}
                      v={x}
                      selected={pref.id === x.id}
                      playing={playing === x.id}
                      onPick={() => setVoice({ ...pref, id: x.id, gender: x.gender })}
                      onPreview={() => preview(x.id, x.lang)}
                    />
                  ))}
                </ul>
              </div>
            ))}
          </div>
        )}
      </Card>

      <Card>
        <CardTitle>Speech to text</CardTitle>
        <p className="mb-3 mt-1 text-xs text-muted">
          Runs on this PC with Whisper (English and Bengali), so your voice never leaves it. Each size is a one-time download from Hugging Face; a bigger one
          hears more accurately but is slower.
        </p>
        {s && (
          <div className="space-y-2">
            {s.error && <div className="text-sm text-bad">Last download failed: {s.error}</div>}
            <ul className="grid gap-2 sm:grid-cols-2">
              {STT_SIZES.map((z) => {
                const active = s.model === z.id;
                return (
                  <li key={z.id} className={cn('flex items-center gap-2 rounded-lg border p-3 text-sm', active ? 'border-accent bg-accent/10' : 'border-line')}>
                    <div className="min-w-0 flex-1">
                      <div className="font-medium">
                        {z.label} <span className="text-xs font-normal text-muted">~{sizes[z.id] ?? '?'} MB</span>
                      </div>
                      <div className="text-xs text-muted">{z.hint}</div>
                    </div>
                    {active && s.installed ? (
                      <Badge tone="ok">{s.loaded ? 'in use' : 'installed'}</Badge>
                    ) : active && s.downloading ? (
                      <Badge tone="accent">downloading…</Badge>
                    ) : (
                      <Button size="sm" variant={active ? 'primary' : 'outline'} disabled={s.downloading || dl.isPending} onClick={() => dl.mutate(z.id)}>
                        {active ? 'Download' : 'Use this size'}
                      </Button>
                    )}
                  </li>
                );
              })}
            </ul>
          </div>
        )}
      </Card>

      <Collapsible title="More voices on this computer" subtitle="Free, private, offline" variant="card">
        <p className="mb-3 text-xs text-muted">
          Free, private and offline. Windows decides which voices exist: add more under Windows Settings &gt; Time &amp; language &gt; Speech (a Bengali pack is
          there too).
        </p>
        <div role="radiogroup" aria-label="Computer voice" className="space-y-1.5">
          <div
            className={cn(
              'flex items-center gap-2 rounded-lg border px-3 py-2 text-sm',
              pref.id === 'device' && !pref.deviceName ? 'border-accent bg-accent/10' : 'border-line',
            )}
          >
            <button
              type="button"
              role="radio"
              aria-checked={pref.id === 'device' && !pref.deviceName}
              className="flex-1 cursor-pointer text-left"
              onClick={() => setVoice({ id: 'device', gender: pref.gender, rate: pref.rate })}
            >
              <span className="font-medium">Automatic</span> <span className="text-xs text-muted">best installed voice for the language</span>
            </button>
          </div>
          {[...enDevice, ...bnDevice].map((d) => {
            const sel = pref.id === 'device' && pref.deviceName === d.name;
            const female = FEMALE_HINT.test(d.name);
            return (
              <div
                key={d.name}
                className={cn('flex items-center gap-2 rounded-lg border px-3 py-2 text-sm', sel ? 'border-accent bg-accent/10' : 'border-line')}
              >
                <button
                  type="button"
                  role="radio"
                  aria-checked={sel}
                  className="flex min-w-0 flex-1 cursor-pointer items-center gap-2 text-left"
                  onClick={() => setVoice({ id: 'device', gender: female ? 'female' : pref.gender, rate: pref.rate, deviceName: d.name })}
                >
                  <span className="truncate font-medium">{d.name}</span>
                  <span className="text-xs text-muted">{d.lang}</span>
                  {female && <Badge tone="neutral">female</Badge>}
                </button>
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={`${playing === `dev:${d.name}` ? 'Stop' : 'Preview'} ${d.name}`}
                  onClick={() => preview(`dev:${d.name}`, d.lang.toLowerCase().startsWith('bn') ? 'bn' : 'en', d.name)}
                >
                  {playing === `dev:${d.name}` ? <Square size={14} /> : <Play size={14} />}
                </Button>
              </div>
            );
          })}
          {!device.length && <p className="text-sm text-muted">No computer voices found in this browser.</p>}
        </div>
      </Collapsible>
    </div>
  );
}
