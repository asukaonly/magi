import type { ReactNode } from 'react';
import { motion } from 'framer-motion';
import type { ChatTimelineMessage } from '@/domain/chat/state';
import { isPendingRunState, normalizeRunState } from '@/domain/chat/run-state';

type RuntimeStatusCardProps = {
  message: ChatTimelineMessage;
  shouldReduceMotion: boolean;
  avatar: ReactNode;
  executionPanel: ReactNode;
};

export const RuntimeStatusCard = ({
  message,
  shouldReduceMotion,
  avatar,
  executionPanel,
}: RuntimeStatusCardProps) => {
  const turnId = String(message.turnId || '').trim();
  const state = normalizeRunState(message.runState?.state) || normalizeRunState(message.traceSummary?.status);
  const active = isPendingRunState(state || 'running');
  const receipt = message.messageKind === 'assistant_final' && !message.streaming
    && (state === 'partial' || state === 'uncertain') && message.content.trim();

  return (
    <motion.div
      key={message.id}
      initial={shouldReduceMotion ? false : { opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: shouldReduceMotion ? 0 : 0.2, ease: 'easeOut' }}
      className="mb-4 flex justify-start"
      data-testid={turnId ? `chat-trace-status-card-${turnId}` : undefined}
    >
      <div className="flex max-w-full gap-3.5">
        {avatar}
        <div className={active ? 'min-w-0 py-1' : 'rounded-xl border border-border/45 bg-[hsl(var(--app-chrome-surface)/0.52)] px-3.5 py-2.5 dark:border-border/60 dark:bg-card/80'}>
          {executionPanel}
          {receipt && <p className="mt-2 whitespace-pre-wrap break-words text-sm leading-6">{receipt}</p>}
        </div>
      </div>
    </motion.div>
  );
};
