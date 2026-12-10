import {
  AlertTriangle, BookOpen, Boxes, CircleHelp, Code2, Compass, Dumbbell, GitBranch, Layers, ListChecks, type LucideIcon, Scale, Sparkles, Workflow,
} from 'lucide-react';

/** A colour and an icon per kind of section, read from its title (PR-07), so a lesson scans like a well-designed guide. */
export interface SectionStyle {
  kind: string;
  icon: LucideIcon;
  /** Tailwind classes: icon tile, left rule, heading tint */
  tile: string;
  rule: string;
  text: string;
}

const S = (kind: string, icon: LucideIcon, c: string): SectionStyle => ({
  kind,
  icon,
  tile: `bg-${c}-500/12 text-${c}-600 dark:text-${c}-300 ring-1 ring-${c}-500/25`,
  rule: `border-l-${c}-500/70`,
  text: `text-${c}-700 dark:text-${c}-300`,
});

// Full class names must appear literally for Tailwind to keep them; this list is the safelist.
// bg-sky-500/12 text-sky-600 dark:text-sky-300 ring-sky-500/25 border-l-sky-500/70 text-sky-700
// bg-indigo-500/12 text-indigo-600 dark:text-indigo-300 ring-indigo-500/25 border-l-indigo-500/70 text-indigo-700
// bg-violet-500/12 text-violet-600 dark:text-violet-300 ring-violet-500/25 border-l-violet-500/70 text-violet-700
// bg-teal-500/12 text-teal-600 dark:text-teal-300 ring-teal-500/25 border-l-teal-500/70 text-teal-700
// bg-emerald-500/12 text-emerald-600 dark:text-emerald-300 ring-emerald-500/25 border-l-emerald-500/70 text-emerald-700
// bg-amber-500/12 text-amber-600 dark:text-amber-300 ring-amber-500/25 border-l-amber-500/70 text-amber-700
// bg-rose-500/12 text-rose-600 dark:text-rose-300 ring-rose-500/25 border-l-rose-500/70 text-rose-700
// bg-fuchsia-500/12 text-fuchsia-600 dark:text-fuchsia-300 ring-fuchsia-500/25 border-l-fuchsia-500/70 text-fuchsia-700
// bg-blue-500/12 text-blue-600 dark:text-blue-300 ring-blue-500/25 border-l-blue-500/70 text-blue-700
// bg-slate-500/12 text-slate-600 dark:text-slate-300 ring-slate-500/25 border-l-slate-500/70 text-slate-700
// dark:text-sky-300 dark:text-indigo-300 dark:text-violet-300 dark:text-teal-300 dark:text-emerald-300 dark:text-amber-300 dark:text-rose-300 dark:text-fuchsia-300 dark:text-blue-300 dark:text-slate-300

const RULES: [RegExp, SectionStyle][] = [
  [/\b(recap|summary|key takeaways?|wrap[- ]?up)\b/i, S('recap', ListChecks, 'emerald')],
  [/\b(try it|exercise|practice|your turn|hands[- ]on|lab)\b/i, S('practice', Dumbbell, 'fuchsia')],
  [/\b(mistakes?|pitfalls?|gotchas?|troubleshoot\w*|traps?|misconceptions?|watch out)\b/i, S('pitfalls', AlertTriangle, 'rose')],
  [/\b(sequence|flow|lifecycle|request|step[- ]by[- ]step|how .* works?|end[- ]to[- ]end)\b/i, S('flow', Workflow, 'teal')],
  [/\b(architecture|components?|building blocks|design|topology|layers?)\b/i, S('architecture', Layers, 'indigo')],
  [/\b(example|walkthrough|code|build|implement\w*|demo|sample)\b/i, S('example', Code2, 'blue')],
  [/\b(limits?|quotas?|pricing|cost|trade[- ]offs?|compare|comparison|vs\.?|alternatives?)\b/i, S('tradeoffs', Scale, 'amber')],
  [/\b(why|matters?|motivation|problem|where it fits|overview|introduc\w*)\b/i, S('why', Compass, 'sky')],
  [/\b(concepts?|core idea|what is|definitions?|terms?)\b/i, S('concept', Sparkles, 'violet')],
  [/\b(setup|install\w*|deploy\w*|configur\w*|getting started|quickstart)\b/i, S('setup', Boxes, 'blue')],
  [/\b(branch|options?|choices?)\b/i, S('options', GitBranch, 'amber')],
  [/\b(question|faq)\b/i, S('faq', CircleHelp, 'violet')],
];

const FALLBACK = S('read', BookOpen, 'slate');

export function sectionStyle(title: string): SectionStyle {
  for (const [rx, st] of RULES) if (rx.test(title)) return st;
  return FALLBACK;
}

/** Gradient for a lesson banner, stable per module index. */
const BANNERS = [
  'from-indigo-600 via-violet-600 to-fuchsia-600',
  'from-teal-600 via-cyan-600 to-sky-600',
  'from-amber-500 via-orange-500 to-rose-500',
  'from-blue-600 via-indigo-600 to-violet-600',
  'from-emerald-600 via-teal-600 to-cyan-600',
  'from-rose-600 via-pink-600 to-fuchsia-600',
];
export const bannerFor = (n: number) => BANNERS[Math.abs(n) % BANNERS.length] as string;
