/* Read-aloud instructor playback (no React). The server writes what a teacher would say (/narration); this plays it, one short
 * piece at a time, with a natural Indian voice from the server (/narration/audio) or the voices installed in the browser. */
import { chunkSentences, pickVoice } from '@/lib/voice';

/** 'device' (this computer's voice) or a natural voice id from Settings > Voice (the legacy 'female'/'male' still work on the server). */
export type VoiceChoice = string;

export interface Player {
  /** Speak one short piece; resolves when it has finished, rejects when it cannot be spoken. */
  play(text: string, rate: number): Promise<void>;
  /** Warm up the next piece so there is no gap. Optional. */
  prefetch?(text: string, rate: number): void;
  stop(): void;
  pause(): void;
  resume(): void;
}

/** Spoken paragraphs -> short pieces (a sentence or two) so each request and each pause is small. */
export function splitForSpeech(chunks: string[], max = 380): string[] {
  return chunks.flatMap((c) => chunkSentences(c, max));
}

export class DevicePlayer implements Player {
  private cancelled = false;
  constructor(private deviceName: string | null = null) {}
  play(text: string, rate: number): Promise<void> {
    return new Promise((resolve, reject) => {
      if (typeof speechSynthesis === 'undefined') return reject(new Error('This browser cannot speak.'));
      this.cancelled = false;
      const u = new SpeechSynthesisUtterance(text);
      const v = pickVoice(speechSynthesis.getVoices(), 'en', this.deviceName); // the voice picked in Settings, else en-IN first
      if (v) {
        u.voice = v;
        u.lang = v.lang;
      } else u.lang = 'en-IN';
      u.rate = rate;
      u.onend = () => resolve();
      u.onerror = (e) => (this.cancelled || e.error === 'canceled' || e.error === 'interrupted' ? resolve() : reject(new Error(e.error || 'speech failed')));
      speechSynthesis.speak(u);
    });
  }
  stop() {
    this.cancelled = true;
    if (typeof speechSynthesis !== 'undefined') speechSynthesis.cancel();
  }
  pause() {
    if (typeof speechSynthesis !== 'undefined') speechSynthesis.pause();
  }
  resume() {
    if (typeof speechSynthesis !== 'undefined') speechSynthesis.resume();
  }
}

export class NaturalPlayer implements Player {
  private audio: HTMLAudioElement | null = null;
  private pending = new Map<string, Promise<string>>();
  private stopped = false;
  constructor(private voice: string) {}

  private fetchUrl(text: string, rate: number): Promise<string> {
    const key = `${rate}|${text}`;
    let p = this.pending.get(key);
    if (!p) {
      p = fetch('/api/study/narration/audio', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text, voice: this.voice, rate }),
        credentials: 'same-origin',
      }).then(async (r) => {
        if (!r.ok) throw new Error(`natural voice unavailable (HTTP ${r.status})`);
        return URL.createObjectURL(await r.blob());
      });
      p.catch(() => this.pending.delete(key));
      this.pending.set(key, p);
    }
    return p;
  }
  prefetch(text: string, rate: number) {
    void this.fetchUrl(text, rate).catch(() => undefined);
  }
  async play(text: string, rate: number): Promise<void> {
    this.stopped = false;
    const url = await this.fetchUrl(text, rate);
    if (this.stopped) return;
    await new Promise<void>((resolve, reject) => {
      const a = new Audio(url);
      this.audio = a;
      a.onended = () => resolve();
      a.onerror = () => reject(new Error('could not play the audio'));
      a.onpause = () => (this.stopped ? resolve() : undefined);
      a.play().catch(reject);
    });
    this.pending.delete(`${rate}|${text}`);
    URL.revokeObjectURL(url);
  }
  stop() {
    this.stopped = true;
    this.audio?.pause();
    this.audio = null;
  }
  pause() {
    this.audio?.pause();
  }
  resume() {
    void this.audio?.play();
  }
}

export interface InstructorEvents {
  onPiece?: (i: number, total: number) => void;
  /** The natural voice failed; the rest is read with the browser's voice. */
  onFallback?: (why: string) => void;
  /** The computer voice picked in Settings > Voice (used when the choice is 'device' or the natural voice fails). */
  deviceName?: string;
}

/** Reads one section's pieces in order. `stop()` ends it quietly (the promise resolves false); a finished read resolves true. */
export class Instructor {
  private player: Player | null = null;
  private token = 0;
  private paused = false;
  constructor(
    private make: (choice: VoiceChoice, deviceName?: string) => Player = (c, d) => (c === 'device' ? new DevicePlayer(d ?? null) : new NaturalPlayer(c)),
  ) {}

  get isPaused() {
    return this.paused;
  }

  async read(chunks: string[], choice: VoiceChoice, rate: number, ev: InstructorEvents = {}): Promise<boolean> {
    this.stop();
    const my = ++this.token;
    const pieces = splitForSpeech(chunks);
    let player = this.make(choice, ev.deviceName);
    this.player = player;
    for (let i = 0; i < pieces.length; i++) {
      if (my !== this.token) return false;
      ev.onPiece?.(i, pieces.length);
      if (pieces[i + 1]) player.prefetch?.(pieces[i + 1]!, rate);
      try {
        await player.play(pieces[i]!, rate);
      } catch (e) {
        if (my !== this.token) return false;
        if (choice === 'device') throw e;
        choice = 'device'; // natural voice unreachable (offline, not installed): carry on with the browser's voice
        ev.onFallback?.(e instanceof Error ? e.message : String(e));
        player = this.make('device', ev.deviceName);
        this.player = player;
        i -= 1;
      }
    }
    return my === this.token;
  }

  pause() {
    this.paused = true;
    this.player?.pause();
  }
  resume() {
    this.paused = false;
    this.player?.resume();
  }
  stop() {
    this.token++;
    this.paused = false;
    this.player?.stop();
    this.player = null;
  }
}
