import { useNavigate } from '@tanstack/react-router';
import { ChevronDown, ChevronLeft, ChevronRight, MessageCircle, Sparkles, Star, Target, ThumbsDown, ThumbsUp, X } from 'lucide-react';
import { useMemo, useRef, useState, type ReactNode } from 'react';
import { errorMessage } from '@/api/client';
import { useCreateGoal } from '@/api/autoHooks';
import { useFeedback, useSendFeedback } from '@/api/feedbackHooks';
import { useCardAction, useDiscuss } from '@/api/hooks';
import type { Card, Source } from '@/api/schema';
import { Dialog } from '@/components/ui/dialog';
import { cn } from '@/lib/cn';
import { Markdown } from '@/lib/markdown';
import { useUi } from '@/store/ui';

/** Today as a bento board: the Day tile, one News card (section bar on top, story pages inside: headline, small thumbnail,
 * summary) and short lists for Ideas and For you. The page itself stays about one screen tall. */

const httpUrl = (u?: string | null) => (u && /^https?:/i.test(u) ? u : undefined);
/** News photos go through this app (private-host guard, size cap, disk cache): the page never contacts news sites directly. */
export const proxied = (u: string) => `/api/news/image?u=${encodeURIComponent(u)}`;
const overview = (body: string) => (body.split(/\n\*\*(?:Headlines|Top items)\*\*/)[0] ?? '').trim();
const plain = (md: string) => md.replace(/[*_`#>[\]]/g, '').replace(/\(https?:[^)]*\)/g, '').replace(/\s+/g, ' ').trim();

/** Tile order and which card categories fold into each tile. Anything unknown lands in "For you". */
export const TILES: { key: string; label: string; cats: string[]; accent: string }[] = [
  { key: 'goodnews', label: 'Good news', cats: ['goodnews'], accent: 'bg-emerald-500' },
  { key: 'india', label: 'India', cats: ['top5', 'local', 'politics', 'business'], accent: 'bg-orange-500' },
  { key: 'tech', label: 'Tech', cats: ['tech'], accent: 'bg-sky-500' },
  { key: 'ai', label: 'AI', cats: ['digest', 'paper', 'community'], accent: 'bg-violet-500' },
  { key: 'lab', label: 'AI labs', cats: ['lab'], accent: 'bg-fuchsia-500' },
  { key: 'idea', label: 'Ideas', cats: [], accent: 'bg-amber-500' },
  { key: 'foryou', label: 'For you', cats: [], accent: 'bg-slate-500' },
];
const SUB: Record<string, string> = { top5: 'Top 5', local: 'Your city', politics: 'Politics', business: 'Business', digest: 'Digest', paper: 'Papers', community: 'Community' };

export function tileOf(c: Card): string {
  if (c.kind === 'greeting') return 'greeting';
  const hit = TILES.find((t) => t.cats.includes(c.category));
  if (hit) return hit.key;
  return c.kind === 'idea' ? 'idea' : 'foryou';
}

export function groupTiles(cards: Card[]) {
  const by = new Map<string, Card[]>();
  for (const c of cards) by.set(tileOf(c), [...(by.get(tileOf(c)) ?? []), c]);
  // "Top 3 for today" leads "For you"; everything else keeps the server's order
  const fy = by.get('foryou');
  if (fy) fy.sort((a, b) => Number(b.category === 'top3') - Number(a.category === 'top3'));
  return { greeting: by.get('greeting') ?? [], tiles: TILES.filter((t) => by.has(t.key)).map((t) => ({ ...t, cards: by.get(t.key)! })) };
}

function useActs() {
  const act = useCardAction();
  const discuss = useDiscuss();
  const navigate = useNavigate();
  const toast = useUi((s) => s.toast);
  const onError = (e: unknown) => toast({ title: 'Action failed', body: errorMessage(e), kind: 'error' });
  return {
    star: (c: Card) => act.mutate({ id: c.id, action: 'star', value: !c.starred }, { onError }),
    read: (c: Card) => !c.read && act.mutate({ id: c.id, action: 'read', value: true }, { onError }),
    dismiss: (c: Card) => act.mutate({ id: c.id, action: 'dismiss', value: true }, { onError }),
    discuss: (c: Card) => discuss.mutate(c.id, { onSuccess: (d) => void navigate({ to: '/chat/$sid', params: { sid: d.session_id } }), onError }),
  };
}

function IconBtn({ label, onClick, children, on }: { label: string; onClick: () => void; children: ReactNode; on?: boolean }) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      aria-pressed={on}
      onClick={onClick}
      className={cn('grid h-6 w-6 place-items-center rounded-md text-muted hover:bg-fg/8 hover:text-fg', on && 'text-amber-500 hover:text-amber-500')}
    >
      {children}
    </button>
  );
}

function CardActions({ card, className }: { card: Card; className?: string }) {
  const a = useActs();
  return (
    <div className={cn('flex shrink-0 items-center', className)}>
      <IconBtn label={card.starred ? `Unstar ${card.title}` : `Star ${card.title}`} on={!!card.starred} onClick={() => a.star(card)}>
        <Star size={13} fill={card.starred ? 'currentColor' : 'none'} />
      </IconBtn>
      <IconBtn label={`Discuss ${card.title}`} onClick={() => a.discuss(card)}>
        <MessageCircle size={13} />
      </IconBtn>
      <IconBtn label={`Dismiss ${card.title}`} onClick={() => a.dismiss(card)}>
        <X size={13} />
      </IconBtn>
    </div>
  );
}

/** A card without links (idea, Top 3, mail triage...): title + two lines, click to expand the full text. */
function NoteRow({ card }: { card: Card }) {
  const [open, setOpen] = useState(false);
  const text = plain(card.body);
  return (
    <li className="group rounded-lg p-2 hover:bg-fg/[0.04]">
      <div className="flex items-start gap-2">
        <button type="button" aria-expanded={open} onClick={() => setOpen((v) => !v)} className="min-w-0 flex-1 cursor-pointer text-left">
          <span className="flex items-center gap-1 text-[13px] font-medium leading-snug text-fg">
            <span className="line-clamp-1">{card.title}</span>
            {text && <ChevronDown size={12} className={cn('shrink-0 text-muted transition-transform', open && 'rotate-180')} />}
          </span>
          {!open && text && <span className="mt-0.5 line-clamp-2 text-xs text-muted">{text}</span>}
        </button>
        <CardActions card={card} className="opacity-60 group-hover:opacity-100 focus-within:opacity-100" />
      </div>
      {open && <Markdown className="mt-1 text-xs">{card.body}</Markdown>}
    </li>
  );
}

export function Tile({ label, accent, count, children, className, actions }: { label: string; accent: string; count?: number; children: ReactNode; className?: string; actions?: ReactNode }) {
  return (
    <section
      aria-label={label}
      className={cn(
        'flex min-h-0 flex-col overflow-hidden rounded-lg border border-line bg-panel shadow-[4px_4px_0_0_var(--color-edge)]',
        className,
      )}
    >
      <header className="flex shrink-0 items-center gap-2 border-b border-line bg-fg/[0.02] px-3.5 py-2">
        <span aria-hidden className={cn('h-2 w-2 rounded-xs', accent)} />
        <h2 className="flex-1 text-xs font-bold uppercase tracking-wider text-fg">{label}</h2>
        {count !== undefined && (
          <span className="rounded-md border border-line bg-bg px-1.5 py-0.5 font-mono text-xs font-bold tabular-nums text-muted">
            {count}
          </span>
        )}
        {actions}
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto [scrollbar-width:thin]">{children}</div>
    </section>
  );
}

/** Tiles that read as a stack of news pages; the rest (Ideas, For you) stay short lists. */
const PAGED = new Set(['goodnews', 'india', 'tech', 'ai', 'lab']);
/** Card text as one readable summary: no source-link lines, no [n] citation marks, no markdown. */
export const summaryOf = (md: string) =>
  plain(md.split('\n').filter((l) => !/^\s*\[[^\]]+\]\(https?:[^)]*\)\s*$/.test(l)).join('\n').replace(/\s*\[\d+\]/g, ''));

type Page = { key: string; card: Card; story?: Source; sub: string };

/** One page per story: digests open into their stories, a single-link card is one page, a card without links is a text page. */
export function toPages(cards: Card[], owned: Set<string>): Page[] {
  const many = cards.length > 1;
  const out: Page[] = [];
  for (const c of cards) {
    const all = (c.sources ?? []).filter((s) => httpUrl(s.url));
    const stories = all.length > 1 ? all.filter((s) => !owned.has(s.url!)) : all;   // a digest skips links that have their own card
    const sub = many ? SUB[c.category] ?? '' : '';
    if (all.length > 1 && stories.length === 0) continue;
    if (stories.length === 0) out.push({ key: String(c.id), card: c, sub });
    else stories.forEach((st, i) => out.push({ key: `${c.id}:${i}`, card: c, story: st, sub }));
  }
  return out;
}

const TONES = ['from-indigo-500 to-violet-600', 'from-emerald-500 to-teal-600', 'from-rose-500 to-orange-500', 'from-sky-500 to-blue-700', 'from-amber-500 to-red-500'];

function SmallThumb({ story, seed }: { story?: Source; seed: number }) {
  const [broken, setBroken] = useState(false);
  const img = httpUrl(story?.image);
  if (img && !broken) return <img src={proxied(img)} alt="" loading="lazy" referrerPolicy="no-referrer" onError={() => setBroken(true)} className="h-16 w-16 shrink-0 rounded-xl object-cover ring-1 ring-line/70 shadow-xs" />;
  return (
    <div aria-hidden className={cn('grid h-16 w-16 shrink-0 place-items-center rounded-xl bg-gradient-to-br text-2xl font-bold text-white/90 shadow-xs ring-1 ring-white/15', TONES[seed % TONES.length])}>
      {(story?.source || '•').trim().charAt(0).toUpperCase()}
    </div>
  );
}

/** What a story's summary was written from (stories.py `basis`); older cards carry none and show nothing. */
const BASIS: Record<string, string> = { article: 'Summarised from the full article', lead: 'Opening of the article (summary not available)', feed: 'From the news feed only (article could not be read)', title: 'Only the headline is available' };

/** One news page: headline top-left (opens the article), small thumbnail top-right, the summary below. */
function NewsPage({ page, seed }: { page: Page; seed: number }) {
  const a = useActs();
  const { card, story } = page;
  const url = httpUrl(story?.url);
  const multi = (card.sources ?? []).filter((s) => httpUrl(s.url)).length > 1;
  const title = (multi ? story?.title : '') || card.title;
  const summary = (story ? (multi ? story.summary || '' : story.summary || summaryOf(card.body)) : summaryOf(card.body)).replace(/\s*\[\d+\]/g, '');
  const meta = [page.sub, story?.source].filter(Boolean).join(' · ');
  return (
    <article aria-label={title} className="flex h-full flex-col gap-2 overflow-y-auto px-3.5 py-2.5 [scrollbar-width:thin]">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          {meta && <div className="mb-0.5 truncate text-xs font-semibold uppercase tracking-wider text-muted">{meta}</div>}
          {url ? (
            <a href={url} target="_blank" rel="noopener noreferrer" onClick={() => a.read(card)} aria-label={`Source ${story?.n ?? 1}: ${title}`} className="line-clamp-3 text-[15px] font-semibold leading-snug text-fg no-underline hover:text-accent">
              {title}
            </a>
          ) : (
            <h3 className="line-clamp-3 text-[15px] font-semibold leading-snug">{title}</h3>
          )}
        </div>
        {story && <SmallThumb story={story} seed={seed} />}
      </div>
      {summary && <p className="text-[13px] leading-relaxed text-fg/80">{summary}</p>}
      {story && BASIS[String(story.basis ?? '')] && <p className="mt-auto text-xs text-muted/80">{BASIS[String(story.basis)]}</p>}
    </article>
  );
}

const ARROW = 'grid h-8 w-8 shrink-0 cursor-pointer place-items-center rounded-full border border-line bg-panel text-fg hover:border-accent hover:text-accent disabled:cursor-default disabled:opacity-30';

type Section = { key: string; label: string; accent: string; cards: Card[] };

/** All news in one card. The top bar picks the section (Good news, India, Tech, AI, AI labs; also its own < > arrows);
 * the arrows at the bottom turn the stories of the active section. Each section remembers its page. On the last story,
 * Next carries on into the next section. Keys: arrows on the bar switch sections, arrows on the story turn pages. */
function NewsDeck({ sections, owned }: { sections: Section[]; owned: Set<string> }) {
  const decks = useMemo(() => sections.map((sec) => ({ ...sec, pages: toPages(sec.cards, owned) })).filter((d) => d.pages.length > 0), [sections, owned]);
  const [activeKey, setActiveKey] = useState<string | null>(null);
  const [pos, setPos] = useState<Record<string, number>>({});
  const [brief, setBrief] = useState(false);
  const [touchX, setTouchX] = useState<number | null>(null);
  const tabs = useRef<(HTMLButtonElement | null)[]>([]);
  if (decks.length === 0) return null;
  const s = Math.max(0, decks.findIndex((d) => d.key === activeKey));
  const deck = decks[s]!;
  const last = deck.pages.length - 1;
  const idx = Math.min(pos[deck.key] ?? 0, last);
  const prevDeck = decks[s - 1];
  const nextDeck = decks[s + 1];

  const pick = (n: number, focus = false) => {
    const d = decks[(n + decks.length) % decks.length]!;
    setActiveKey(d.key);
    setBrief(false);
    if (focus) tabs.current[(n + decks.length) % decks.length]?.focus();
  };
  const turn = (dir: number) => {
    const n = idx + dir;
    if (n > last && nextDeck) return pick(s + 1);                                      // run on into the next section
    if (n < 0 && prevDeck) {
      setPos((p) => ({ ...p, [prevDeck.key]: prevDeck.pages.length - 1 }));
      return pick(s - 1);
    }
    setPos((p) => ({ ...p, [deck.key]: Math.min(Math.max(n, 0), last) }));
  };
  const briefs = deck.cards
    .filter((c) => (c.sources ?? []).filter((x) => httpUrl(x.url)).length > 1)
    .map((c) => ({ id: c.id, sub: SUB[c.category], text: overview(c.body) }))
    .filter((x) => x.text);
  const current = deck.pages[idx];
  const total = decks.reduce((n, d) => n + d.pages.length, 0);

  return (
    <section aria-label="News" className="flex h-[20rem] min-h-0 flex-col overflow-hidden rounded-lg border border-line bg-panel shadow-[4px_4px_0_0_var(--color-edge)] md:col-span-1 xl:col-span-2 xl:h-full">
      <header className="flex items-center gap-1 border-b border-line/70 bg-fg/[0.015] px-2.5 py-2">
        <button type="button" className={cn(ARROW, 'h-7 w-7')} aria-label="Previous section" onClick={() => pick(s - 1)}>
          <ChevronLeft size={15} />
        </button>
        <div
          role="tablist"
          aria-label="News sections"
          className="flex min-w-0 flex-1 gap-1 overflow-x-auto px-1 [scrollbar-width:none]"
          onKeyDown={(e) => {
            if (e.key === 'ArrowRight') { e.preventDefault(); pick(s + 1, true); }
            if (e.key === 'ArrowLeft') { e.preventDefault(); pick(s - 1, true); }
          }}
        >
          {decks.map((d, n) => (
            <button
              key={d.key}
              ref={(el) => { tabs.current[n] = el; }}
              type="button"
              role="tab"
              id={`news-tab-${d.key}`}
              aria-selected={n === s}
              aria-controls="news-panel"
              tabIndex={n === s ? 0 : -1}
              onClick={() => pick(n)}
              className={cn(
                'flex shrink-0 cursor-pointer items-center gap-1.5 rounded-full px-3 py-1 text-xs font-medium transition-all duration-150',
                n === s
                  ? 'bg-gradient-to-r from-blue-600 to-indigo-600 text-white shadow-[0_2px_10px_-2px_rgba(37,99,235,0.45)]'
                  : 'text-muted hover:bg-fg/[0.06] hover:text-fg',
              )}
            >
              <span aria-hidden className={cn('h-1.5 w-1.5 rounded-full', n === s ? 'bg-white' : d.accent)} />
              {d.label}
              <span className={cn('font-mono text-xs tabular-nums', n === s ? 'text-white/80' : 'text-muted/70')}>{d.pages.length}</span>
            </button>
          ))}
        </div>
        {briefs.length > 0 && (
          <button type="button" aria-pressed={brief} onClick={() => setBrief((v) => !v)} className="inline-flex shrink-0 items-center gap-1 rounded-md px-1.5 py-0.5 text-xs text-accent hover:bg-accent/10">
            <Sparkles size={11} /> {brief ? 'Stories' : 'Brief'}
          </button>
        )}
        <button type="button" className={cn(ARROW, 'h-7 w-7')} aria-label="Next section" onClick={() => pick(s + 1)}>
          <ChevronRight size={15} />
        </button>
      </header>

      <div key={deck.key} id="news-panel" role="tabpanel" aria-labelledby={`news-tab-${deck.key}`} className="page-slide-in flex min-h-0 flex-1 flex-col">
        {brief ? (
          <div className="min-h-0 flex-1 space-y-2 overflow-y-auto p-3 [scrollbar-width:thin]">
            {briefs.map((x) => (
              <div key={x.id}>
                {x.sub && <div className="mb-0.5 text-xs font-semibold uppercase tracking-wider text-muted">{x.sub}</div>}
                <Markdown className="text-xs">{x.text}</Markdown>
              </div>
            ))}
          </div>
        ) : (
          <div
            role="region"
            aria-roledescription="carousel"
            aria-label={`${deck.label} stories`}
            tabIndex={0}
            onKeyDown={(e) => {
              if (e.key === 'ArrowRight') turn(1);
              if (e.key === 'ArrowLeft') turn(-1);
            }}
            onTouchStart={(e) => setTouchX(e.touches[0]?.clientX ?? null)}
            onTouchEnd={(e) => {
              const dx = (e.changedTouches[0]?.clientX ?? 0) - (touchX ?? 0);
              if (touchX !== null && Math.abs(dx) > 40) turn(dx < 0 ? 1 : -1);
              setTouchX(null);
            }}
            className="min-h-0 flex-1 overflow-hidden outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent"
          >
            <div key={deck.key} className="flex h-full transition-transform duration-300 ease-out" style={{ transform: `translateX(-${idx * 100}%)` }}>
              {deck.pages.map((p, n) => (
                <div key={p.key} className="h-full w-full shrink-0" aria-hidden={n !== idx} inert={n !== idx}>
                  <NewsPage page={p} seed={n} />
                </div>
              ))}
            </div>
          </div>
        )}
        <footer className="flex items-center gap-2 border-t border-line px-2 py-1.5">
          <button type="button" className={ARROW} aria-label={idx === 0 && prevDeck ? `Back to ${prevDeck.label}` : `Previous in ${deck.label}`} disabled={brief || (idx === 0 && !prevDeck)} onClick={() => turn(-1)}>
            <ChevronLeft size={16} />
          </button>
          <div className="flex min-w-0 flex-col">
            <span className="text-xs tabular-nums text-muted" aria-live="polite">
              {deck.label} · {idx + 1} / {deck.pages.length}
            </span>
            <div className="flex gap-0.5" aria-hidden>
              {deck.pages.slice(0, 16).map((p, n) => (
                <span key={p.key} className={cn('h-1 rounded-full transition-all', n === idx ? 'w-3 bg-accent' : 'w-1 bg-line')} />
              ))}
            </div>
          </div>
          <div className="flex flex-1 justify-center">{current && !brief && <CardActions card={current.card} />}</div>
          <span className="hidden text-xs text-muted sm:inline">{total} stories</span>
          {idx === last && nextDeck && !brief ? (
            <button type="button" onClick={() => turn(1)} aria-label={`Next section: ${nextDeck.label}`} className="inline-flex h-8 shrink-0 cursor-pointer items-center gap-1 rounded-full border border-accent/50 px-3 text-xs font-medium text-accent hover:bg-accent hover:text-white">
              {nextDeck.label} <ChevronRight size={14} />
            </button>
          ) : (
            <button type="button" className={ARROW} aria-label={`Next in ${deck.label}`} disabled={brief || idx === last} onClick={() => turn(1)}>
              <ChevronRight size={16} />
            </button>
          )}
        </footer>
      </div>
    </section>
  );
}

/** Brain notes (dream.py) carry a 💭 prefix; everything else is tagged by its own category. */
const ideaTag = (c: Card) => (c.title.startsWith('💭') || c.category === 'cognitive' ? 'Brain note' : c.category || 'Idea');
const IDEA_TONES = ['border-l-amber-400', 'border-l-violet-400', 'border-l-sky-400', 'border-l-emerald-400', 'border-l-rose-400'];

/** Explorer ideas (PO-63): one per lens, built from a fresh outside signal. Their category is the lens label. */
export const EXPLORE_LENSES = ['App gap', 'Solo venture', 'Learn now', 'Open source', 'Act on events'];
const isExplore = (c: Card) => EXPLORE_LENSES.includes(c.category);

/** PO-63/64: what the user can do with an explorer idea. Each choice is feedback the explorer learns from (lens weights, topic cooldowns). */
function IdeaChoices({ card }: { card: Card }) {
  const fb = useSendFeedback('card', String(card.id));
  const sent = useFeedback('card', String(card.id)).data;
  const goal = useCreateGoal();
  const toast = useUi((s) => s.toast);
  const [why, setWhy] = useState<string | null>(null);
  const signal = sent && 'signal' in sent ? sent.signal : undefined;
  const onError = (e: unknown) => toast({ title: 'Could not save that', body: errorMessage(e), kind: 'error' });
  const btn = 'inline-flex items-center gap-1 rounded-full border border-line px-2 py-0.5 text-xs hover:bg-fg/[0.06] aria-pressed:bg-accent/10 aria-pressed:text-accent';
  if (why !== null)
    return (
      <form
        className="mt-2 flex gap-1"
        onSubmit={(e) => {
          e.preventDefault();
          fb.mutate({ signal: 'down', note: why.trim() }, { onError, onSuccess: () => setWhy(null) });
        }}
      >
        <input autoFocus aria-label="Why not for you" value={why} onChange={(e) => setWhy(e.target.value)} placeholder="Why not? (optional)" className="min-w-0 flex-1 rounded border border-line bg-bg px-2 py-0.5 text-xs" />
        <button type="submit" className={btn}>Send</button>
      </form>
    );
  return (
    <div className="mt-2 flex flex-wrap gap-1">
      <button type="button" aria-pressed={signal === 'up'} className={btn} onClick={() => fb.mutate({ signal: 'up' }, { onError })}>
        <ThumbsUp size={11} /> More like this
      </button>
      <button type="button" aria-pressed={signal === 'down'} className={btn} onClick={() => setWhy('')}>
        <ThumbsDown size={11} /> Not for me
      </button>
      <button
        type="button"
        className={btn}
        onClick={() =>
          goal.mutate({ title: card.title.slice(0, 120), outcome: plain(card.body).slice(0, 300) }, { onError, onSuccess: () => toast({ title: 'Saved as a goal', body: card.title, kind: 'info' }) })
        }
      >
        <Target size={11} /> Save as goal
      </button>
    </div>
  );
}

/** One idea as a compact HUD card: tag, title, summary, and bottom-anchored actions. Clicking "Read more" opens a focus dialog so the zero-scroll board stays crisp. */
function IdeaCard({ card, tone }: { card: Card; tone: string }) {
  const [open, setOpen] = useState(false);
  const text = plain(card.body);
  const title = card.title.replace(/^💭\s*/, '');
  const links = (card.sources ?? []).filter((s) => httpUrl(s.url));
  return (
    <>
      <li
        className={cn(
          'group flex h-full min-h-0 flex-col rounded-lg border border-line border-l-4 bg-panel p-3 shadow-[3px_3px_0_0_var(--color-edge)] transition-all duration-150 hover:-translate-x-[1px] hover:-translate-y-[1px] hover:border-accent/60 hover:shadow-[4px_4px_0_0_var(--color-edge)]',
          tone,
        )}
      >
        <div className="mb-1 flex items-center gap-2">
          <span className="truncate rounded-md border border-line bg-fg/[0.03] px-2 py-0.5 font-mono text-xs font-semibold uppercase tracking-wider text-muted">
            {ideaTag(card)}
          </span>
          <span className="flex-1" />
          <CardActions card={card} className="opacity-65 transition-opacity group-hover:opacity-100 focus-within:opacity-100" />
        </div>
        <h3 className="line-clamp-2 text-[13.5px] font-semibold leading-snug text-fg">{title}</h3>
        <p className="mt-1 line-clamp-3 text-xs leading-relaxed text-muted">{text}</p>
        {(text.length > 110 || isExplore(card)) && (
          <div className="mt-auto flex flex-col gap-1.5 pt-2">
            {text.length > 110 && (
              <button type="button" aria-expanded={open} onClick={() => setOpen(true)} className="self-start text-xs font-medium text-accent hover:underline">
                Read more
              </button>
            )}
            {isExplore(card) && <IdeaChoices card={card} />}
          </div>
        )}
      </li>
      <Dialog open={open} onOpenChange={setOpen} title={title} description={ideaTag(card)}>
        <div className="max-h-[65vh] space-y-3 overflow-y-auto pr-1">
          {isExplore(card) ? (
            <Markdown className="text-sm">{card.body}</Markdown>
          ) : (
            <p className="whitespace-pre-wrap text-sm leading-relaxed text-fg/90">{text}</p>
          )}
          {links.length > 0 && (
            <ol className="space-y-1 border-t border-line/70 pt-2 text-xs">
              {links.map((s, i) => (
                <li key={s.url}>
                  <a href={httpUrl(s.url)} target="_blank" rel="noreferrer" className="text-accent hover:underline">
                    [{i + 1}] {s.title || s.url}
                  </a>
                </li>
              ))}
            </ol>
          )}
          {isExplore(card) && <IdeaChoices card={card} />}
        </div>
      </Dialog>
    </>
  );
}

const IDEAS_PER_PAGE = 3;

/** Ideas as a paginated 3-card HUD deck: all ideas are 1-click accessible with zero vertical scrolling. */
function IdeasStrip({ cards, className }: { cards: Card[]; className?: string }) {
  const [page, setPage] = useState(0);
  const totalPages = Math.max(1, Math.ceil(cards.length / IDEAS_PER_PAGE));
  const safePage = Math.min(page, totalPages - 1);
  const visible = cards.slice(safePage * IDEAS_PER_PAGE, safePage * IDEAS_PER_PAGE + IDEAS_PER_PAGE);

  const pager = totalPages > 1 && (
    <div className="flex items-center gap-1.5">
      <button
        type="button"
        aria-label="Previous ideas"
        disabled={safePage === 0}
        onClick={() => setPage((p) => Math.max(0, p - 1))}
        className={cn(ARROW, 'h-6 w-6')}
      >
        <ChevronLeft size={13} />
      </button>
      <span className="font-mono text-xs tabular-nums text-muted">
        {safePage + 1}/{totalPages}
      </span>
      <button
        type="button"
        aria-label="Next ideas"
        disabled={safePage >= totalPages - 1}
        onClick={() => setPage((p) => Math.min(totalPages - 1, p + 1))}
        className={cn(ARROW, 'h-6 w-6')}
      >
        <ChevronRight size={13} />
      </button>
    </div>
  );

  return (
    <Tile label="Ideas" accent="bg-amber-500" count={cards.length} actions={pager} className={cn('xl:h-full', className)}>
      <ul className="grid h-full grid-cols-1 items-stretch gap-3 p-3 sm:grid-cols-2 xl:grid-cols-3">
        {visible.map((c, i) => (
          <IdeaCard key={c.id} card={c} tone={IDEA_TONES[(safePage * IDEAS_PER_PAGE + i) % IDEA_TONES.length]!} />
        ))}
      </ul>
    </Tile>
  );
}

/** For you: short notes, each expandable in place. */
function ListTile({ label, accent, cards, className }: { label: string; accent: string; cards: Card[]; className?: string }) {
  return (
    <Tile label={label} accent={accent} count={cards.length} className={cn('h-[18rem] xl:h-full', className)}>
      <ul className="space-y-1 p-1.5">
        {cards.map((c) => (
          <NoteRow key={c.id} card={c} />
        ))}
      </ul>
    </Tile>
  );
}

/** The whole board. `lead` (greeting + agenda + to-do on Today) takes the first slot so it sits left of Good news. */
export function NewsBoard({ cards, empty, lead }: { cards: Card[]; empty: string; lead?: (greeting: Card[]) => ReactNode }) {
  const { greeting, tiles } = groupTiles(cards);
  const owned = useMemo(() => {
    const links = cards.map((c) => (c.sources ?? []).filter((s) => httpUrl(s.url)));
    return new Set(links.filter((l) => l.length === 1).map((l) => l[0]!.url!));
  }, [cards]);
  const leadTile = lead ? lead(greeting) : greeting.length ? <GreetingTile cards={greeting} /> : null;
  const ideas = tiles.find((t) => t.key === 'idea');
  const forYou = tiles.find((t) => t.key === 'foryou');
  if (cards.length === 0 && !lead) return <div className="px-4 py-10 text-center text-sm text-muted">{empty}</div>;
  return (
    <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:h-[calc(100dvh-5.25rem)] xl:min-h-[38rem] xl:grid-cols-3 xl:grid-rows-[minmax(0,1fr)_minmax(0,1fr)]">
      {leadTile}
      <NewsDeck sections={tiles.filter((t) => PAGED.has(t.key))} owned={owned} />
      {ideas && <IdeasStrip cards={ideas.cards} className={forYou ? 'md:col-span-2' : 'md:col-span-2 xl:col-span-3'} />}
      {forYou && <ListTile label={forYou.label} accent={forYou.accent} cards={forYou.cards} className={ideas ? 'md:col-span-2 xl:col-span-1' : 'md:col-span-2 xl:col-span-3'} />}
      {cards.length === 0 && <div className="grid place-items-center rounded-2xl border border-dashed border-line p-6 text-center text-sm text-muted md:col-span-1">{empty}</div>}
    </div>
  );
}

export function GreetingTile({ cards, children }: { cards: Card[]; children?: ReactNode }) {
  const g = cards[0];
  return (
    <section
      aria-label={g?.title ?? 'Your day'}
      className={cn(
        'md:h-[20rem] xl:h-full',
        'relative flex min-h-0 flex-col gap-2 overflow-hidden rounded-lg border border-blue-500/30 bg-gradient-to-br from-blue-500/[0.06] via-indigo-500/[0.03] to-violet-500/[0.07] p-3.5 shadow-[4px_4px_0_0_var(--color-edge)] dark:border-blue-400/25 dark:from-blue-950/50 dark:via-indigo-950/40 dark:to-violet-950/50',
      )}
    >
      {g && (
        <div className="shrink-0">
          <h2 className="text-lg font-semibold leading-tight tracking-tight text-fg">{g.title}</h2>
          <p title={plain(g.body)} className="mt-0.5 line-clamp-2 text-xs leading-relaxed text-muted">{plain(g.body)}</p>
        </div>
      )}
      {children && <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto [scrollbar-width:thin]">{children}</div>}
    </section>
  );
}
