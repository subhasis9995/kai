import { Loader2, Mic, Square } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Recorder, type RecState } from '@/lib/voice';
import { useUi } from '@/store/ui';

export function MicButton({
  onTranscript,
  label = 'Speak',
  className = '',
}: {
  onTranscript: (text: string) => void;
  label?: string;
  className?: string;
}) {
  const [recState, setRecState] = useState<RecState>('idle');
  const onTranscriptRef = useRef(onTranscript);
  onTranscriptRef.current = onTranscript;
  const toast = useUi((s) => s.toast);

  const recRef = useRef<Recorder | null>(null);
  if (!recRef.current) {
    recRef.current = new Recorder({
      onState: setRecState,
      onText: (res) => {
        const clean = (res.text || '').trim();
        if (clean) onTranscriptRef.current(clean);
      },
      onError: (e) => toast({ title: 'Microphone error', body: e.hint ? `${e.message} — ${e.hint}` : e.message, kind: 'error' }),
    });
  }

  useEffect(() => () => recRef.current?.stop(), []);

  const toggle = () => {
    const r = recRef.current;
    if (!r) return;
    if (recState === 'recording') r.stop();
    else if (recState === 'idle') {
      r.start().catch((e: Error) => toast({ title: 'Could not open microphone', body: e.message, kind: 'error' }));
    }
  };

  return (
    <Button
      type="button"
      size="sm"
      variant={recState === 'recording' ? 'danger' : 'outline'}
      disabled={recState === 'processing'}
      onClick={toggle}
      aria-label={recState === 'recording' ? 'Stop recording' : recState === 'processing' ? 'Transcribing' : label}
      title={recState === 'recording' ? 'Stop recording' : label}
      className={className}
    >
      {recState === 'processing' ? (
        <Loader2 size={13} className="animate-spin" />
      ) : recState === 'recording' ? (
        <Square size={12} />
      ) : (
        <Mic size={13} />
      )}
    </Button>
  );
}
