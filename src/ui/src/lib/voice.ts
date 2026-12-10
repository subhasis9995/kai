/* Voice helpers: pure functions (unit tested) + browser Recorder/Speaker. English + Bengali only. */

/** Remove markdown, citations, links and the Sources footer so only speakable text remains. */
export function speakable(md: string): string {
  let t = String(md ?? '');
  t = t.replace(/\n\s*Sources:[\s\S]*$/i, '');
  t = t.replace(/```[\s\S]*?```/g, ' code omitted. ');
  t = t.replace(/!?\[([^\]]*)\]\((https?:[^)]*)\)/g, '$1');
  t = t.replace(/https?:\/\/\S+/g, '');
  t = t.replace(/\[\d+\]/g, '');
  t = t.replace(/^\s*\|.*\|\s*$/gm, ' ');
  t = t.replace(/[*_`#>~]+/g, '');
  t = t.replace(/^\s*[-•]\s+/gm, '');
  t = t
    .replace(/\s*\n+\s*/g, '. ')
    .replace(/\.\s*\./g, '.')
    .replace(/\s{2,}/g, ' ');
  return t.trim();
}

/** Split into sentence chunks (English . ? ! and the Bengali danda), each at most `max` chars. */
export function chunkSentences(text: string, max = 220): string[] {
  const parts = String(text ?? '').match(/[^.!?।]+[.!?।]*/g) ?? [];
  const out: string[] = [];
  let cur = '';
  for (let p of parts) {
    p = p.trim();
    if (!p) continue;
    while (p.length > max) {
      let cut = p.lastIndexOf(' ', max);
      if (cut < 40) cut = max;
      if (cur) {
        out.push(cur);
        cur = '';
      }
      out.push(p.slice(0, cut).trim());
      p = p.slice(cut).trim();
    }
    if ((cur + ' ' + p).trim().length <= max) cur = (cur + ' ' + p).trim();
    else {
      if (cur) out.push(cur);
      cur = p;
    }
  }
  if (cur) out.push(cur);
  return out;
}

export function detectLang(text: string): 'bn' | 'en' {
  return /[ঀ-৿]/.test(text ?? '') ? 'bn' : 'en';
}

export interface VoiceLike {
  name: string;
  lang: string;
  localService?: boolean;
}

/** Prefer a saved voice, then offline voices, then any voice for the language; null when none exists. */
export function pickVoice<T extends VoiceLike>(voices: T[], lang: 'bn' | 'en', prefName?: string | null): T | null {
  const want = lang === 'bn' ? ['bn-in', 'bn-bd', 'bn'] : ['en-in', 'en-gb', 'en-us', 'en'];
  const norm = (v: T) =>
    String(v.lang ?? '')
      .toLowerCase()
      .replace('_', '-');
  const rank = (v: T) => want.findIndex((w) => norm(v) === w || norm(v).startsWith(`${w}-`));
  const matches = voices.filter((v) => rank(v) >= 0);
  if (prefName) {
    const p = matches.find((v) => v.name === prefName);
    if (p) return p;
  }
  matches.sort((a, b) => (a.localService ? 0 : 10) + rank(a) - ((b.localService ? 0 : 10) + rank(b)));
  return matches[0] ?? null;
}

export interface VoiceChoicePref {
  id: string;
  gender: 'female' | 'male';
  rate: number;
  deviceName?: string;
}

const NATURAL_DEFAULT = {
  en: { female: 'en-IN-NeerjaNeural', male: 'en-IN-PrabhatNeural' },
  bn: { female: 'bn-IN-TanishaaNeural', male: 'bn-IN-BashkarNeural' },
} as const;

/** The natural voice for a reply in `lang`: the one picked, or - when it speaks the other language - the same gender in this language. */
export function naturalFor(pref: VoiceChoicePref, lang: 'bn' | 'en'): string {
  return pref.id.startsWith(`${lang}-`) ? pref.id : NATURAL_DEFAULT[lang][pref.gender];
}

/** Energy-based end-of-speech detector: feed(rms, nowMs) is true once the user has stopped talking. */
export function silenceDetector(opts: { threshold?: number; holdMs?: number; minSpeechMs?: number } = {}) {
  const thr = opts.threshold ?? 0.008;
  const hold = opts.holdMs ?? 2500;
  const minSpeech = opts.minSpeechMs ?? 300;
  let speechStart: number | null = null;
  let lastLoud = 0;
  return (rms: number, now: number): boolean => {
    if (rms >= thr) {
      if (speechStart === null) speechStart = now;
      lastLoud = now;
      return false;
    }
    return speechStart !== null && now - speechStart >= minSpeech && now - lastLoud >= hold;
  };
}

/* ------------------------------- browser-only ------------------------------- */

export class Speaker {
  private queue: { text: string; lang: 'bn' | 'en' }[] = [];
  private speaking = false;
  constructor(
    private opts: { onNoVoice?: (lang: 'bn' | 'en') => void; rate?: () => number; voice?: () => VoiceChoicePref; onFallback?: (why: string) => void } = {},
  ) {}

  available(): boolean {
    return typeof speechSynthesis !== 'undefined';
  }
  hasVoice(lang: 'bn' | 'en'): boolean {
    return this.available() && !!pickVoice(speechSynthesis.getVoices(), lang);
  }
  busy(): boolean {
    return this.speaking || this.queue.length > 0;
  }
  speak(md: string): boolean {
    if (!this.available()) return false;
    const text = speakable(md);
    if (!text) return false;
    const lang = detectLang(text);
    const natural = (this.opts.voice?.().id ?? 'device') !== 'device';
    if (lang === 'bn' && !natural && !this.hasVoice('bn')) {
      this.opts.onNoVoice?.('bn');
      return false;
    }
    chunkSentences(text).forEach((c) => this.queue.push({ text: c, lang }));
    this.next();
    return true;
  }
  /** Barge-in: talking over the assistant stops it. */
  cancel(): void {
    this.queue = [];
    this.speaking = false;
    this.gen++;
    this.audio?.pause();
    this.audio = null;
    if (this.available()) speechSynthesis.cancel();
  }
  private audio: HTMLAudioElement | null = null;
  private gen = 0;

  private next(): void {
    if (this.speaking) return;
    const q = this.queue.shift();
    if (!q) return;
    const pref = this.opts.voice?.();
    this.speaking = true;
    if (pref && pref.id !== 'device') {
      void this.playNatural(q, naturalFor(pref, q.lang), pref.rate);
      return;
    }
    this.playDevice(q, pref?.deviceName ?? null, pref?.rate);
  }

  private done = () => {
    this.speaking = false;
    this.next();
  };

  private playDevice(q: { text: string; lang: 'bn' | 'en' }, name: string | null, rate?: number): void {
    const u = new SpeechSynthesisUtterance(q.text);
    const v = pickVoice(speechSynthesis.getVoices(), q.lang, name);
    if (v) {
      u.voice = v;
      u.lang = v.lang;
    } else u.lang = q.lang === 'bn' ? 'bn-IN' : 'en-IN';
    u.rate = rate ?? this.opts.rate?.() ?? 1;
    u.onend = u.onerror = this.done;
    speechSynthesis.speak(u);
  }

  /** A natural voice from the server; if it cannot be reached (offline, engine missing) this piece is read by the computer's own voice. */
  private async playNatural(q: { text: string; lang: 'bn' | 'en' }, voice: string, rate: number): Promise<void> {
    const my = this.gen;
    try {
      const r = await fetch('/api/voice/tts/audio', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: q.text, voice, rate }),
        credentials: 'same-origin',
      });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const url = URL.createObjectURL(await r.blob());
      if (my !== this.gen) return URL.revokeObjectURL(url);
      const a = new Audio(url);
      this.audio = a;
      a.onended = a.onerror = () => {
        URL.revokeObjectURL(url);
        if (my === this.gen) this.done();
      };
      await a.play();
    } catch (e) {
      if (my !== this.gen) return;
      this.opts.onFallback?.(e instanceof Error ? e.message : 'unreachable'); // never fail silently: the caller can tell the user
      this.playDevice(q, null, rate);
    }
  }
}

export type RecState = 'idle' | 'recording' | 'processing';

export class Recorder {
  private rec: MediaRecorder | null = null;
  private chunks: Blob[] = [];
  private stream: MediaStream | null = null;
  private ctx: AudioContext | null = null;
  private raf = 0;
  state: RecState = 'idle';

  constructor(
    private h: {
      onState?: (s: RecState) => void;
      onText: (d: { text: string; language: string }) => void;
      onError?: (e: Error & { hint?: string; code?: string }) => void;
      autoStop?: boolean;
    },
  ) {}

  private set(s: RecState) {
    this.state = s;
    this.h.onState?.(s);
  }
  private cleanup() {
    if (this.raf) cancelAnimationFrame(this.raf);
    this.raf = 0;
    void this.ctx?.close().catch(() => undefined);
    this.ctx = null;
    this.stream?.getTracks().forEach((t) => t.stop());
    this.stream = null;
  }

  async start(): Promise<void> {
    if (this.state !== 'idle') return;
    if (!navigator.mediaDevices || typeof MediaRecorder === 'undefined') throw new Error('Microphone is not available here.');
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    this.stream = stream;
    this.chunks = [];
    const mime =
      typeof MediaRecorder.isTypeSupported === 'function'
        ? (['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/mp4'].find((m) => MediaRecorder.isTypeSupported(m)) ?? '')
        : '';
    const rec = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
    this.rec = rec;
    rec.ondataavailable = (e) => {
      if (e.data && e.data.size > 0) this.chunks.push(e.data);
    };
    rec.onstop = () => void this.finish(rec.mimeType || mime);
    rec.start(250);
    this.set('recording');
    if (this.h.autoStop !== false) this.watchSilence(stream);
  }

  private watchSilence(stream: MediaStream) {
    const Ctx = window.AudioContext;
    this.ctx = new Ctx();
    const an = this.ctx.createAnalyser();
    an.fftSize = 1024;
    this.ctx.createMediaStreamSource(stream).connect(an);
    const buf = new Float32Array(an.fftSize);
    const det = silenceDetector();
    const t0 = performance.now();
    const tick = () => {
      an.getFloatTimeDomainData(buf);
      let sum = 0;
      for (const v of buf) sum += v * v;
      const now = performance.now();
      if (det(Math.sqrt(sum / buf.length), now) || now - t0 > 60_000) {
        this.stop();
        return;
      }
      this.raf = requestAnimationFrame(tick);
    };
    tick();
  }

  stop(): void {
    if (this.rec?.state === 'recording') this.rec.stop();
  }

  private async finish(mime: string): Promise<void> {
    const type = mime || 'audio/webm';
    const ext = type.includes('mp4') ? 'mp4' : type.includes('ogg') ? 'ogg' : 'webm';
    const blob = new Blob(this.chunks, { type });
    this.cleanup();
    this.set('processing');
    try {
      const fd = new FormData();
      fd.append('audio', blob, `voice.${ext}`);
      const res = await fetch('/api/voice/stt', { method: 'POST', body: fd, credentials: 'same-origin' });
      const d = (await res.json()) as { text?: string; language?: string; error?: { message: string; hint?: string; code?: string } };
      if (!res.ok || !d.text) {
        const err = new Error(d.error?.message ?? 'Speech recognition failed') as Error & { hint?: string; code?: string };
        err.hint = d.error?.hint;
        err.code = d.error?.code;
        throw err;
      }
      this.set('idle');
      this.h.onText({ text: d.text, language: d.language ?? 'en' });
    } catch (e) {
      this.set('idle');
      this.h.onError?.(e as Error);
    }
  }
}
