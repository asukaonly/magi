import { memo, type ReactNode } from 'react';
import { Lightbulb } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { usePointMenuTrigger, type PointMenuAnchor } from '@/components/ui/point-menu';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { AssistantRuntimePanel } from './AssistantRuntimePanel';
import type { ChatTimelineMessage } from '@/domain/chat/state';
import { effortSchema, readReasoningPreference } from '@/domain/chat/reasoning';
import { createMarkdownComponents } from '@/components/ui/markdown-components';
import { useStreamingText } from '@/hooks/useStreamingText';
import { assistantNameClass, userBubbleClass, assistantBodyClass, userTextClass, assistantTextClass } from './chat-styles';

type TranscriptTimelineMessageProps = {
  message: ChatTimelineMessage;
  content?: string;
  assistantName: string;
  userNameLabel: string;
  timestampLabel: string;
  shouldReduceMotion: boolean;
  isGroupedContinuation?: boolean;
  isGroupedWithNext?: boolean;
  avatar: ReactNode;
  headerExtras?: ReactNode;
  aboveBubble?: ReactNode;
  bubbleTop?: ReactNode;
  bubbleFooter?: ReactNode;
  runtimePanel?: ReactNode;
  belowBubble?: ReactNode;
  onOpenContextMenu?: (anchor: PointMenuAnchor) => void;
};

// Main chat transcript renders assistant markdown at the ``comfortable`` density
// (larger type / airier spacing tuned for Chinese prose). The component map is
// shared with secondary surfaces via createMarkdownComponents — see
// components/ui/markdown-components.tsx.
const assistantMarkdownComponents = createMarkdownComponents('comfortable');

const remarkPlugins = [remarkGfm];
const AssistantMarkdown = memo(function AssistantMarkdown({ content }: { content: string }) {
  return <ReactMarkdown remarkPlugins={remarkPlugins} components={assistantMarkdownComponents}>
    {content}
  </ReactMarkdown>;
});

export const TranscriptTimelineMessage = ({
  message,
  content,
  assistantName,
  userNameLabel,
  timestampLabel,
  shouldReduceMotion,
  isGroupedContinuation = false,
  isGroupedWithNext = false,
  avatar,
  headerExtras,
  aboveBubble,
  bubbleTop,
  bubbleFooter,
  runtimePanel,
  belowBubble,
  onOpenContextMenu,
}: TranscriptTimelineMessageProps) => {
  const contextMenuTrigger = usePointMenuTrigger(onOpenContextMenu);
  const { t } = useTranslation();
  const renderedContent = typeof content === 'string' ? content : message.content;
  // Drip-animate streaming assistant content so the chunk-burst arrival
  // pattern (~500ms IPC poll batches) reveals as a continuous typewriter
  // rather than stepping in chunks. Disabled when prefers-reduced-motion is
  // on (passed via shouldReduceMotion) or when the message isn't streaming
  // (in which case the hook is a pure pass-through).
  const isAssistantStreaming = message.role === 'assistant' && Boolean(message.streaming);
  const drippedContent = useStreamingText(
    String(renderedContent || ''),
    isAssistantStreaming,
    { disabled: shouldReduceMotion },
  );
  const displayContent = message.role === 'assistant' ? drippedContent : renderedContent;
  const isUserMessage = message.role === 'user';
  const reasoningPreference = isUserMessage
    ? readReasoningPreference(message.payload)
    : null;
  const fixed = isUserMessage && !reasoningPreference
    ? effortSchema.safeParse(message.payload?.reasoning_effort).data : null;
  const effort = fixed ? t(`chat.reasoning.effort.${fixed}`) : null;
  const showProgress = Boolean(message.streaming && !String(displayContent || '').trim());
  const isInterim = message.messageKind === 'assistant_interim' && runtimePanel !== undefined;
  const displayName = isUserMessage ? userNameLabel : assistantName;
  const headerActions = headerExtras ? (
    <span className="pointer-events-none inline-flex items-center gap-2 opacity-0 transition-opacity duration-150 group-hover/message:pointer-events-auto group-hover/message:opacity-100 group-focus-within/message:pointer-events-auto group-focus-within/message:opacity-100">
      {headerExtras}
    </span>
  ) : null;
  const headerTime = (
    <span className="text-xs dark:text-[11px] tabular-nums text-muted-foreground opacity-0 transition-opacity duration-150 group-hover/message:opacity-100 group-focus-within/message:opacity-100">
      {timestampLabel}
    </span>
  );
  const suppressAssistantIdentity = !isUserMessage && isGroupedContinuation;
  const headerName = (
    <span
      className={isUserMessage
        ? 'text-[12px] font-medium text-muted-foreground opacity-0 transition-opacity duration-150 group-hover/message:opacity-100 group-focus-within/message:opacity-100'
        : suppressAssistantIdentity
          ? 'sr-only'
          : assistantNameClass}
    >
      {displayName}
    </span>
  );
  const bottomSpacingClass = isUserMessage
    ? 'mb-4'
    : isGroupedWithNext
      ? 'mb-2.5'
      : 'mb-6';
  const hasUserTextBody = Boolean(bubbleTop || displayContent || reasoningPreference || effort || bubbleFooter);

  return (
  <div
    className={`group/message ${bottomSpacingClass} flex ${isUserMessage ? 'justify-end' : 'justify-start'}`}
  >
    <div className={isUserMessage ? 'flex max-w-[82%] flex-row-reverse gap-3' : 'flex w-full gap-3.5'}>
      {isUserMessage ? null : suppressAssistantIdentity ? <span aria-hidden="true" className="w-7 shrink-0" /> : avatar}
      <div className={isUserMessage ? 'flex min-w-0 flex-col items-end' : 'relative flex min-w-0 flex-1 flex-col items-start'}>
        {suppressAssistantIdentity ? (
          <div
            data-testid="transcript-continuation-header"
            className="pointer-events-none absolute -top-5 right-0 z-10 flex items-center gap-2 rounded-md bg-[hsl(var(--chat-surface)/0.92)] px-1.5 py-0.5 opacity-0 backdrop-blur-xs transition-opacity duration-150 group-hover/message:pointer-events-auto group-hover/message:opacity-100 group-focus-within/message:pointer-events-auto group-focus-within/message:opacity-100"
          >
            {headerName}
            {headerTime}
            {headerActions}
          </div>
        ) : (
          <div className="mb-1 flex items-center gap-2">
            {isUserMessage ? (
              <>
                {headerActions}
                {headerTime}
                {headerName}
              </>
            ) : (
              <>
                {headerName}
                {headerTime}
                {headerActions}
              </>
            )}
          </div>
        )}
        {isUserMessage ? (
          hasUserTextBody ? (
            <>
              {aboveBubble ? (
                <div data-testid="transcript-user-attachments" className="mb-1.5 flex w-full justify-end">
                  {aboveBubble}
                </div>
              ) : null}
              <div
                data-testid="transcript-message-body"
                role={onOpenContextMenu ? 'group' : undefined}
                tabIndex={onOpenContextMenu ? 0 : undefined}
                {...contextMenuTrigger}
                className={userBubbleClass}
              >
                {bubbleTop}
                {displayContent || reasoningPreference || effort ? (
                  <>
                    <p className={userTextClass}>
                      {effort ? (
                        <span
                          className="mr-1.5 inline-flex items-center gap-0.5 align-middle text-xs font-medium text-primary"
                          title={t('chat.reasoning.fixedValue', { level: effort })}
                        >
                          <Lightbulb className="h-3 w-3" aria-hidden />{effort}
                        </span>
                      ) : null}
                      {reasoningPreference ? (
                        <>
                          <span className="text-primary">/{reasoningPreference}</span>
                          {displayContent ? ' ' : null}
                        </>
                      ) : null}
                      {displayContent}
                    </p>
                    {bubbleFooter}
                  </>
                ) : null}
              </div>
            </>
          ) : (
            <div
              data-testid="transcript-message-body"
              role={onOpenContextMenu ? 'group' : undefined}
              tabIndex={onOpenContextMenu ? 0 : undefined}
              {...contextMenuTrigger}
              className="w-fit max-w-full"
            >
              {aboveBubble}
            </div>
          )
        ) : (
          <div
            data-testid="transcript-message-body"
            role={onOpenContextMenu ? 'group' : undefined}
            tabIndex={onOpenContextMenu ? 0 : undefined}
            {...contextMenuTrigger}
            className={assistantBodyClass}
          >
            {bubbleTop}
            <div className={assistantTextClass}>
              {runtimePanel === undefined ? (
                <AssistantRuntimePanel runtimeStatuses={message.runtimeStatuses} streaming={message.streaming} showProgress={showProgress} shouldReduceMotion={shouldReduceMotion} />
              ) : runtimePanel}
              {!isInterim && (
                <AssistantMarkdown content={displayContent} />
              )}
              {bubbleFooter}
            </div>
          </div>
        )}
        {belowBubble}
      </div>
    </div>
  </div>
  );
};
