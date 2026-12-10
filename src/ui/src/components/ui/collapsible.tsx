import * as React from 'react';
import { ChevronDown } from 'lucide-react';
import { cn } from '@/lib/cn';

interface CollapsibleContextValue {
  open: boolean;
  toggle: () => void;
  id: string;
}

const CollapsibleContext = React.createContext<CollapsibleContextValue | null>(null);

export function useCollapsible() {
  const context = React.useContext(CollapsibleContext);
  if (!context) {
    throw new Error('useCollapsible must be used within a CollapsibleRoot');
  }
  return context;
}

export interface CollapsibleRootProps extends React.HTMLAttributes<HTMLDivElement> {
  open?: boolean;
  defaultOpen?: boolean;
  onOpenChange?: (open: boolean) => void;
}

export function CollapsibleRoot({
  open: controlledOpen,
  defaultOpen = false,
  onOpenChange,
  className,
  children,
  ...props
}: CollapsibleRootProps) {
  const [uncontrolledOpen, setUncontrolledOpen] = React.useState(defaultOpen);
  const isOpen = controlledOpen !== undefined ? controlledOpen : uncontrolledOpen;
  const id = React.useId();

  const toggle = React.useCallback(() => {
    const next = !isOpen;
    if (controlledOpen === undefined) {
      setUncontrolledOpen(next);
    }
    onOpenChange?.(next);
  }, [isOpen, controlledOpen, onOpenChange]);

  return (
    <CollapsibleContext.Provider value={{ open: isOpen, toggle, id }}>
      <div className={cn('w-full', className)} data-state={isOpen ? 'open' : 'closed'} {...props}>
        {children}
      </div>
    </CollapsibleContext.Provider>
  );
}

export interface CollapsibleTriggerProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  asChild?: boolean;
}

export function CollapsibleTrigger({ className, children, ...props }: CollapsibleTriggerProps) {
  const { open, toggle, id } = useCollapsible();
  return (
    <button
      type="button"
      aria-expanded={open}
      aria-controls={`${id}-content`}
      onClick={toggle}
      className={cn('flex w-full items-center justify-between text-left select-none cursor-pointer', className)}
      {...props}
    >
      {children}
    </button>
  );
}

export interface CollapsibleContentProps extends React.HTMLAttributes<HTMLDivElement> {
  innerClassName?: string;
}

export function CollapsibleContent({ className, innerClassName, children, ...props }: CollapsibleContentProps) {
  const { open, id } = useCollapsible();
  return (
    <div
      id={`${id}-content`}
      role="region"
      inert={!open}
      className={cn(
        'grid transition-[grid-template-rows] duration-[240ms] ease-out',
        open ? 'grid-rows-[1fr]' : 'grid-rows-[0fr]',
        className,
      )}
      {...props}
    >
      <div className={cn('min-h-0 overflow-hidden', innerClassName)}>
        {children}
      </div>
    </div>
  );
}

/* ========================================================================= */
/* High-Level Enterprise Collapsible Container Component                     */
/* ========================================================================= */

export interface CollapsibleProps {
  title: React.ReactNode;
  subtitle?: React.ReactNode;
  badge?: React.ReactNode;
  actions?: React.ReactNode;
  icon?: React.ReactNode;
  open?: boolean;
  defaultOpen?: boolean;
  onOpenChange?: (open: boolean) => void;
  children: React.ReactNode;
  className?: string;
  headerClassName?: string;
  contentClassName?: string;
  chevronPosition?: 'left' | 'right';
  variant?: 'card' | 'ghost' | 'subtle' | 'sidebar' | 'raw';
}

export function Collapsible({
  title,
  subtitle,
  badge,
  actions,
  icon,
  open: controlledOpen,
  defaultOpen = false,
  onOpenChange,
  children,
  className,
  headerClassName,
  contentClassName,
  chevronPosition = 'right',
  variant = 'card',
}: CollapsibleProps) {
  const [uncontrolledOpen, setUncontrolledOpen] = React.useState(defaultOpen);
  const isOpen = controlledOpen !== undefined ? controlledOpen : uncontrolledOpen;

  const toggle = () => {
    const next = !isOpen;
    if (controlledOpen === undefined) {
      setUncontrolledOpen(next);
    }
    onOpenChange?.(next);
  };

  const variants = {
    card: 'rounded-xl border border-line bg-panel shadow-xs',
    ghost: 'border-b border-line/60 bg-transparent py-1',
    subtle: 'rounded-xl border border-line/50 bg-bg/60',
    sidebar: 'bg-transparent text-side-fg',
    raw: '',
  };

  const chevronEl = (
    <ChevronDown
      size={15}
      aria-hidden="true"
      className={cn(
        'shrink-0 text-muted transition-transform duration-200 ease-out',
        isOpen && 'rotate-180 text-fg',
        variant === 'sidebar' && isOpen && 'text-side-strong',
      )}
    />
  );

  return (
    <div
      className={cn(variants[variant], 'w-full overflow-hidden transition-colors', className)}
      data-state={isOpen ? 'open' : 'closed'}
    >
      <div
        role="button"
        tabIndex={0}
        aria-expanded={isOpen}
        onClick={toggle}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            toggle();
          }
        }}
        className={cn(
          'flex items-center gap-2.5 select-none cursor-pointer text-left',
          variant === 'card' && 'px-3.5 py-3 hover:bg-fg/[0.02]',
          variant === 'subtle' && 'px-3 py-2.5 hover:bg-fg/[0.02]',
          variant === 'ghost' && 'px-1 py-2 hover:bg-fg/[0.03] rounded-lg',
          variant === 'sidebar' && 'px-2 py-1.5 hover:bg-side-hi rounded-lg text-side-fg hover:text-side-strong',
          headerClassName,
        )}
      >
        {chevronPosition === 'left' && chevronEl}
        {icon && <span className="shrink-0 text-muted">{icon}</span>}
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2">
            <span className={cn('text-sm font-semibold truncate', variant === 'sidebar' ? 'text-side-muted font-medium text-xs' : 'text-fg')}>
              {title}
            </span>
            {badge && <span className="shrink-0">{badge}</span>}
          </div>
          {subtitle && <p className="text-xs text-muted truncate mt-0.5">{subtitle}</p>}
        </div>

        {actions && (
          <div
            className="flex items-center gap-1.5 shrink-0"
            onClick={(e) => e.stopPropagation()}
            onKeyDown={(e) => e.stopPropagation()}
          >
            {actions}
          </div>
        )}

        {chevronPosition === 'right' && chevronEl}
      </div>

      <div
        role="region"
        inert={!isOpen}
        className={cn(
          'grid transition-[grid-template-rows] duration-[240ms] ease-out',
          isOpen ? 'grid-rows-[1fr]' : 'grid-rows-[0fr]',
        )}
      >
        <div className="min-h-0 overflow-hidden">
          <div
            className={cn(
              variant === 'card' && 'border-t border-line/50 p-3.5 pt-3',
              variant === 'subtle' && 'border-t border-line/40 p-3 pt-2.5',
              variant === 'ghost' && 'pt-2 px-1',
              variant === 'sidebar' && 'pt-1 pb-1.5',
              contentClassName,
            )}
          >
            {children}
          </div>
        </div>
      </div>
    </div>
  );
}
