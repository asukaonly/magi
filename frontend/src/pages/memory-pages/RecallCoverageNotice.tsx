import { useTranslation } from 'react-i18next';
import type { MemorySearchResultPayload } from '@/api/modules/memory';
import { Button } from '@/components/ui/button';
import { MEMORY_EMPTY_PANEL_CLASS } from './MemoryPageFrame';

type Trace = MemorySearchResultPayload['trace'];
type Issue = NonNullable<Trace['recall_issues']>[number] | 'assertion_incomplete';

/** Use the search contract. Raw stage diagnostics can include intentional skips and empty results. */
export function recallIssues(trace: Trace): Issue[] {
  const issues = new Set<Issue>(trace.recall_issues);
  if (!issues.size && trace.model_budget?.degraded) issues.add('retrieval_incomplete');
  if (trace.assertion_semantic_incomplete && !issues.has('retrieval_incomplete')) issues.add('assertion_incomplete');
  return [...issues];
}

interface Props {
  issues: Issue[];
  hasHits: boolean;
  onRetry: () => void;
}

export function RecallCoverageNotice({ issues, hasHits, onRetry }: Props) {
  const { t } = useTranslation('app');
  const messages = {
    expansion_incomplete: hasHits ? 'memory.recall.expansionIncomplete' : 'memory.recall.expansionNoHits',
    relevance_unverified: hasHits ? 'memory.recall.relevanceUnverified' : 'memory.recall.relevanceUnchecked',
    vector_unavailable: 'memory.recall.vectorUnavailable',
    retrieval_incomplete: 'memory.recall.semanticIncomplete',
    assertion_incomplete: 'memory.recall.partial',
  } satisfies Record<Issue, string>;
  const subtle = hasHits && issues.length === 1 && issues[0] === 'expansion_incomplete';
  return (
    <div role={subtle ? 'status' : 'alert'} className={subtle
      ? 'flex flex-wrap items-center gap-x-2 text-sm text-[hsl(var(--memory-muted))]'
      : `${MEMORY_EMPTY_PANEL_CLASS} space-y-2`}>
      {issues.map(issue => <p key={issue}>{t(messages[issue])}</p>)}
      <Button variant={subtle ? 'ghost' : 'outline'} size="sm" onClick={onRetry}>{t('common.retry')}</Button>
    </div>
  );
}
