import { useId, useState } from 'react';
import type { PdfField } from '@/api/docHooks';
import { Button } from '@/components/ui/button';
import { Input, Label, Select } from '@/components/ui/input';

export type Values = Record<string, string | boolean>;

/** Typed form for the fields of a PDF: text, checkbox, radio, dropdown. Required fields are marked and enforced. */
export function FormPanel({ fields, submitLabel, busy, onSubmit }: { fields: PdfField[]; submitLabel: string; busy?: boolean; onSubmit: (v: Values) => void }) {
  const uid = useId();  // several forms can be on one page: element ids must not collide
  const [v, setV] = useState<Values>({});
  const fillable = fields.filter((f) => f.fillable && !f.readonly);
  const missing = fillable.filter((f) => f.required && f.type !== 'checkbox' && !String(v[f.name] ?? '').trim());
  const set = (name: string, val: string | boolean) => setV((c) => ({ ...c, [name]: val }));
  return (
    <form
      className="space-y-3"
      aria-label="Form fields"
      onSubmit={(e) => {
        e.preventDefault();
        if (missing.length) return;
        onSubmit(v);
      }}
    >
      {fillable.map((f) => (
        <div key={f.name}>
          {f.type === 'checkbox' ? (
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={!!v[f.name]} onChange={(e) => set(f.name, e.target.checked)} />
              {f.name}
              {f.required && <span aria-hidden className="text-bad">*</span>}
            </label>
          ) : f.type === 'radio' ? (
            <fieldset>
              <legend className="mb-1 text-sm">
                {f.name}
                {f.required && <span aria-hidden className="text-bad"> *</span>}
              </legend>
              <div className="flex flex-wrap gap-3">
                {(f.options ?? []).map((o) => (
                  <label key={o.value} className="flex items-center gap-1.5 text-sm">
                    <input type="radio" name={f.name} checked={v[f.name] === o.value} onChange={() => set(f.name, o.value)} />
                    {o.label}
                  </label>
                ))}
              </div>
            </fieldset>
          ) : f.type === 'dropdown' || f.type === 'list' ? (
            <>
              <Label htmlFor={`${uid}-${f.name}`}>
                {f.name}
                {f.required ? ' *' : ''}
              </Label>
              <Select id={`${uid}-${f.name}`} value={String(v[f.name] ?? '')} onChange={(e) => set(f.name, e.target.value)}>
                <option value="">Choose…</option>
                {(f.options ?? []).map((o) => (
                  <option key={o.value} value={o.label}>
                    {o.label}
                  </option>
                ))}
              </Select>
            </>
          ) : (
            <>
              <Label htmlFor={`${uid}-${f.name}`}>
                {f.name}
                {f.required ? ' *' : ''}
              </Label>
              <Input id={`${uid}-${f.name}`} value={String(v[f.name] ?? '')} onChange={(e) => set(f.name, e.target.value)} />
            </>
          )}
        </div>
      ))}
      {fields.some((f) => !f.fillable) && <p className="text-xs text-muted">Signature and button fields cannot be filled automatically: {fields.filter((f) => !f.fillable).map((f) => f.name).join(', ')}.</p>}
      {missing.length > 0 && <p role="alert" className="text-xs text-warn">Still needed: {missing.map((f) => f.name).join(', ')}</p>}
      <Button type="submit" variant="primary" disabled={busy || missing.length > 0}>
        {submitLabel}
      </Button>
    </form>
  );
}
