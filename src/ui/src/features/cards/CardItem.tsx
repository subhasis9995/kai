import type { Card } from '@/api/schema';
import { NewsBoard } from './NewsBoard';

/** Cards for one day (Archive) as the same bento board Today uses. */
export function CardGroups({ cards, empty }: { cards: Card[]; empty: string }) {
  return <NewsBoard cards={cards} empty={empty} />;
}
