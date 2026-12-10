/** Answer view (ADR-013, SPEC-answerview AV-2). Mirrors src/kai/answer_view.py; tests/test_answer_view.py checks
 * that this union, the Python catalog and the AnswerView switch list the same block types. Plain data only. */

export type Cite = number[];
export type Tone = 'good' | 'bad' | 'warn' | 'neutral';

export type AnswerBlock =
  | { type: 'headline'; text: string; value?: string; unit?: string; as_of?: string; cite?: Cite }
  | { type: 'keypoints'; items: { text: string; icon?: string; cite?: Cite }[] }
  | { type: 'table'; columns: string[]; rows: string[][]; caption?: string; highlight_col?: number }
  | { type: 'chart'; kind: 'bar' | 'line' | 'donut'; labels: string[]; series: { name: string; values: number[] }[]; unit?: string; caption?: string }
  | { type: 'stats'; items: { label: string; value: string; delta?: string; tone?: Tone }[] }
  | { type: 'steps'; items: { title: string; detail?: string }[] }
  | { type: 'compare'; options: { name: string; pros: string[]; cons: string[]; verdict?: string }[] }
  | { type: 'list'; items: { title: string; subtitle?: string; meta?: string; url?: string; open?: string; badge?: string; tone?: Tone; cite?: Cite }[] }
  | { type: 'callout'; tone: 'info' | 'warn' | 'tip' | 'error'; text: string }
  | { type: 'code'; lang: string; text: string; filename?: string; output?: string; checked?: 'ran' | 'not_run' | 'failed' }
  | { type: 'markdown'; text: string }
  | { type: 'followups'; items: string[] }
  | { type: 'prose'; title?: string; sections: { heading?: string; text: string }[] }
  | { type: 'timeline'; items: { date: string; title: string; detail?: string; cite?: Cite }[] }
  | { type: 'checklist'; items: { text: string; done?: boolean }[] }
  | { type: 'quote'; text: string; who?: string; cite?: Cite }
  | { type: 'image'; src: string; alt: string; caption?: string; credit?: string }
  | { type: 'place'; name: string; address?: string; maps_url: string }
  | { type: 'math'; tex: string }
  | { type: 'diagram'; mermaid: string; alt?: string; caption?: string }
  | { type: 'svgdiagram'; svg: string; nodes: { id: string; label: string; sub?: string; focal?: boolean }[]; edges: { from: string; to: string; label?: string }[]; alt?: string; caption?: string }
  | { type: 'actions'; items: { label: string; send?: string; open?: string }[] }
  | { type: 'choices'; question?: string; items: string[] }
  | { type: 'exercise'; prompt: string; hint?: string; solution?: string };

export type Shape = 'plain' | 'prose' | 'structured' | 'mixed' | 'status';

export interface AnswerViewData {
  v: number;
  by: 'rules' | 'local';
  shape: Shape;
  blocks: AnswerBlock[];
}

export interface AnswerSource {
  n: number;
  title: string;
  url: string;
  host?: string;
  fetched?: string;
}
