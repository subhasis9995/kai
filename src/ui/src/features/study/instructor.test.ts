import { describe, expect, it } from 'vitest';
import { Instructor, splitForSpeech, type Player, type VoiceChoice } from './instructor';

class Fake implements Player {
  spoken: string[] = [];
  constructor(private fail = false, private gate?: Promise<void>) {}
  async play(t: string) {
    if (this.fail) throw new Error('offline');
    await this.gate;
    this.spoken.push(t);
  }
  stop() {}
  pause() {}
  resume() {}
}

describe('splitForSpeech', () => {
  it('keeps short paragraphs and splits long ones at sentences', () => {
    expect(splitForSpeech(['Hello class.'])).toEqual(['Hello class.']);
    const long = Array.from({ length: 12 }, (_, i) => `This is sentence number ${i} of a long paragraph.`).join(' ');
    const out = splitForSpeech([long], 120);
    expect(out.length).toBeGreaterThan(3);
    expect(out.every((p) => p.length <= 120)).toBe(true);
    expect(out.join(' ')).toBe(long);
  });
});

describe('Instructor', () => {
  it('reads every piece in order and reports true', async () => {
    const p = new Fake();
    const ins = new Instructor(() => p);
    expect(await ins.read(['One.', 'Two.'], 'female', 1)).toBe(true);
    expect(p.spoken).toEqual(['One.', 'Two.']);
  });

  it('falls back to the device voice when the natural voice fails, without losing the piece', async () => {
    const made: VoiceChoice[] = [];
    const device = new Fake();
    const ins = new Instructor((c) => {
      made.push(c);
      return c === 'device' ? device : new Fake(true);
    });
    let why = '';
    expect(await ins.read(['One.', 'Two.'], 'female', 1, { onFallback: (w) => (why = w) })).toBe(true);
    expect(made).toEqual(['female', 'device']);
    expect(device.spoken).toEqual(['One.', 'Two.']);
    expect(why).toBe('offline');
  });

  it('a device voice that fails is an error, not a loop', async () => {
    const ins = new Instructor(() => new Fake(true));
    await expect(ins.read(['One.'], 'device', 1)).rejects.toThrow('offline');
  });

  it('stop ends the read quietly and a newer read wins', async () => {
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    const slow = new Fake(false, gate);
    const ins = new Instructor(() => slow);
    const first = ins.read(['One.', 'Two.'], 'male', 1);
    ins.stop();
    release();
    expect(await first).toBe(false);
    expect(slow.spoken).not.toContain('Two.');
  });
});
