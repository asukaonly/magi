import { type ReactNode, type RefObject, useLayoutEffect, useRef, useState } from 'react';
import { MemoryEvidenceDetail } from '@/components/memory/evidence/MemoryEvidenceButton';
import type { MemoryEvidenceTarget } from '@/domain/memory/evidence';

type Stage = 'preview' | 'complete' | 'partial';
type Reader = { target: MemoryEvidenceTarget; trigger: HTMLButtonElement };
interface RecallResultsProps {
  stage: Stage;
  viewport: RefObject<HTMLDivElement | null>;
  input: RefObject<HTMLInputElement | null>;
  onChanged: () => void;
  children: (open: (target: MemoryEvidenceTarget, trigger: HTMLButtonElement) => void) => ReactNode;
}

/** Keep a scrolled or keyboard-focused row in place when new groups arrive above it. */
function usePreviewAnchor({ stage, viewport, input }: RecallResultsProps) {
  const list = useRef<HTMLDivElement>(null);
  const anchor = useRef<{ row: HTMLElement; top: number; focused: boolean } | null>(null);
  useLayoutEffect(() => {
    const frame = viewport.current;
    const container = list.current;
    if (!frame) return;
    if (stage !== 'preview') {
      const previous = anchor.current;
      anchor.current = null;
      if (previous?.row.isConnected) {
        frame.scrollTop += previous.row.getBoundingClientRect().top - previous.top;
      } else if (previous?.focused && document.activeElement === document.body) {
        input.current?.focus();
      }
      return;
    }
    if (!container) return;
    const remember = () => {
      const focus = document.activeElement;
      const focused = container.contains(focus) && focus?.closest('article');
      const top = frame.getBoundingClientRect().top;
      const row = focused || (frame.scrollTop > 0
        && Array.from(container.querySelectorAll('article')).find(item => item.getBoundingClientRect().bottom > top));
      anchor.current = row ? { row, top: row.getBoundingClientRect().top, focused: Boolean(focused) } : null;
    };
    remember();
    frame.addEventListener('scroll', remember);
    frame.addEventListener('focusin', remember);
    return () => {
      frame.removeEventListener('scroll', remember);
      frame.removeEventListener('focusin', remember);
    };
  }, [stage, viewport, input]);
  return list;
}

/** The independently authorized reader outlives a reranked row, not the search scope. */
export function RecallResults(props: RecallResultsProps) {
  const [reader, setReader] = useState<Reader | null>(null);
  const list = usePreviewAnchor(props);
  const rows = props.children((target, trigger) => setReader({ target, trigger }));
  return <>
    {rows && (
      <div ref={list} data-testid="memory-recall-results" data-search-stage={props.stage} className="space-y-5">
        {rows}
      </div>
    )}
    {reader && <MemoryEvidenceDetail
      target={reader.target}
      onClose={() => setReader(null)}
      restoreFocus={() => {
        if (reader.trigger.isConnected) reader.trigger.focus();
        else props.input.current?.focus();
      }}
      onChanged={() => {
        setReader(null);
        props.onChanged();
      }}
    />}
  </>;
}
