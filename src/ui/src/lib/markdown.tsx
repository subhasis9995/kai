import ReactMarkdown from 'react-markdown';
import rehypeSanitize from 'rehype-sanitize';
import remarkGfm from 'remark-gfm';
import { Children, type ReactNode } from 'react';
import { Diagram } from '@/features/chat/answer/Diagram';
import { cn } from './cn';

export type CiteSource = { n: number; title: string; url: string; host?: string };

const textOf = (c: ReactNode): string =>
  Children.toArray(c)
    .map((x) => (typeof x === 'string' || typeof x === 'number' ? String(x) : ''))
    .join('');

const hostOf = (url: string) => {
  try {
    return new URL(url).hostname.replace(/^www\./, '');
  } catch {
    return url;
  }
};

/** Sanitised markdown (no raw HTML). Links open in the system browser context, never inside the app.
 * A link whose text is a citation number becomes a small superscript chip; a bare URL shows its host, never the URL (ADR-013 D4).
 * Code blocks with language-mermaid are rendered using the interactive Diagram component. */
export function Markdown({ children, className, sources }: { children: string; className?: string; sources?: CiteSource[] }) {
  const byUrl = new Map((sources ?? []).map((s) => [s.url, s]));
  return (
    <div className={cn('md break-words', className)}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[rehypeSanitize]}
        components={{
          a: ({ href, children: c }) => {
            if (!href || !(/^https?:\/\//i.test(href) || /^\/api\/[\w\-./]+$/.test(href))) return <span>{c}</span>;   // our own report pages (same origin) are links too
            const label = textOf(c);
            const src = byUrl.get(href);
            if (src && /^\d{1,2}$/.test(label)) {
              return (
                <sup className="cite">
                  <a href={href} target="_blank" rel="noopener noreferrer" title={`${src.title} · ${src.host ?? hostOf(href)}`} aria-label={`Source ${label}: ${src.title}`}>
                    {label}
                  </a>
                </sup>
              );
            }
            return (
              <a href={href} target="_blank" rel="noopener noreferrer" title={href}>
                {label === href ? hostOf(href) : c}
              </a>
            );
          },
          pre: ({ children: c, ...props }) => {
            const child = Children.toArray(c)[0];
            if (child && typeof child === 'object' && 'props' in child) {
              const p = (child as { props?: { className?: unknown } }).props;
              if (typeof p?.className === 'string' && p.className.includes('language-mermaid')) {
                return <>{c}</>;
              }
            }
            return <pre {...props}>{c}</pre>;
          },
          code: ({ className: codeClass, children: c, ...props }) => {
            if (codeClass?.includes('language-mermaid')) {
              const src = textOf(c).trim();
              return <Diagram source={src} />;
            }
            return <code className={codeClass} {...props}>{c}</code>;
          },
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}

