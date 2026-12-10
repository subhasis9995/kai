import { AlertCircle, BellOff, Layers, Tag } from 'lucide-react';
import { type ComponentType } from 'react';
import { type CategorizedMailItem } from '@/api/googleHooks';
import { type Tone } from '@/components/ui/badge';

export type CategoryFilter = 'all' | 'needs_reply' | 'promotional' | 'no_reply' | 'ignore';

export const CATEGORY_META: Record<
  CategorizedMailItem['category'],
  { label: string; tone: Tone; icon: ComponentType<{ size?: number; className?: string }> }
> = {
  needs_reply: { label: 'Needs Reply', tone: 'warn', icon: AlertCircle },
  promotional: { label: 'Offer & Promo', tone: 'accent', icon: Tag },
  no_reply: { label: 'No-Reply / Automated', tone: 'neutral', icon: BellOff },
  ignore: { label: 'Informational', tone: 'neutral', icon: Layers },
};
