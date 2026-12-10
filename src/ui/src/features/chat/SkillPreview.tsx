import { Check, X } from 'lucide-react';
import { useContext } from 'react';
import { AnswerSend } from './answer/AnswerView';

export interface SkillPreviewData {
  name: string;
  passed: boolean;
  staged?: boolean;
  risk?: string;
  checks?: Record<string, boolean>;
  actions?: { label: string; send: string }[];
}

const LABEL: Record<string, string> = { lint: 'Format', review: 'Review', routing: 'Routing', trial: 'Trial run' };

/** Under a Skill Studio reply: what was checked and the one-click answers. Approve is only ever a person's click; a button whose command still
 *  needs the user's own words (it contains a `<placeholder>`) is not shown, the reply text tells them what to type. */
export function SkillPreview({ preview }: { preview: SkillPreviewData }) {
  const send = useContext(AnswerSend);
  const acts = (preview.actions ?? []).filter((a) => !a.send.includes('<'));
  const checks = Object.entries(preview.checks ?? {});
  if (!checks.length && !acts.length) return null;
  return (
    <div className="mt-2 space-y-2" data-testid="skill-preview">
      {checks.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {checks.map(([k, ok]) => (
            <span key={k} className={`flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs ${ok ? 'border-emerald-500/40 text-emerald-600' : 'border-red-500/40 text-red-600'}`}>
              {ok ? <Check size={11} /> : <X size={11} />}{LABEL[k] ?? k}
            </span>
          ))}
          {preview.risk && <span className="rounded-full border border-line px-2 py-0.5 text-xs text-muted">Highest risk: {preview.risk}</span>}
        </div>
      )}
      {send && acts.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {acts.map((a) => (
            <button key={a.send} type="button" onClick={() => send(a.send)}
              className={`cursor-pointer rounded-full px-3 py-1 text-xs font-medium ${a.label === 'Approve' ? 'bg-accent text-accent-fg hover:brightness-110' : 'border border-accent/40 bg-accent/[0.06] text-accent hover:bg-accent/15'}`}>
              {a.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
