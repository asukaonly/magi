import type { PreviewTurn } from '@/api/modules/chatPreview';

/** Bound the quoted sample by Unicode code points and retain only the most recent context. */
export function adjustmentSample(history: PreviewTurn[], question: string, reply: string) {
  const excerpt = (value: string, size: number) => Array.from(value).slice(0, size).join('');
  return {
    history: history.slice(-4).map(turn => ({ role: turn.role, content: excerpt(turn.content, 1000) })),
    question: excerpt(question, 2000),
    reply: excerpt(reply, 3200),
  };
}
