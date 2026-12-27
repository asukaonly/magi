import { ExternalLink, RefreshCw } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { PersonaReferenceDossier, PersonaReferenceSource } from '@/api/modules/personas';

const notices = new Map([
  ['Public-source verification was disabled.', 'disabled'],
  ['Generated from the model\'s unverified prior knowledge.', 'prior'],
  ['The public material may describe a different reference. Confirm the identity again.', 'mismatch'],
  ['The research did not identify the selected reference.', 'unknownIdentity'],
  ['Unresolved conflicts prevent verification.', 'conflict'],
  ['No reliable citation established this identity.', 'unknownIdentity'],
  ['Public evidence is not broad enough for the requested fidelity.', 'insufficient'],
  ['Public reference material could not be fetched.', 'unavailable'],
  ['Public sources could not be fetched. Identity remains unverified.', 'unavailable'],
  ['Please confirm the intended reference and scope.', 'review'],
  ['Duplicate document. Not counted as independent evidence.', 'duplicate'],
  ['Page returned an unsuccessful HTTP status.', 'unavailable'],
  ['The page returned no readable text.', 'empty'],
  ['This URL cannot be fetched.', 'blocked'],
  ['The final page URL is invalid.', 'blocked'],
  ['Fetch failed or the page was blocked.', 'blocked'],
  ['Fetch failed.', 'unavailable'],
]);

type Discovery = PersonaReferenceDossier['discovery_status'];

export function DiscoveryNotice({ status, paused = false }: { status: Discovery; paused?: boolean }) {
  const { t } = useTranslation('onboarding');
  if (!status || status === 'completed') return null;
  return <span role={paused ? 'alert' : 'status'} className="mt-1 block text-xs leading-5 text-amber-700 dark:text-amber-400">
    {paused && <span>{t('personaPreview.reference.discovery.paused')} · </span>}
    {t(`personaPreview.reference.discovery.${status}`)}
  </span>;
}

export function ReferenceNotice({ text, discovery }: { text: string; discovery?: Discovery }) {
  const { t } = useTranslation('onboarding');
  const key = notices.get(text) ?? (text.startsWith('Fetch failed (') ? 'unavailable' : undefined);
  if (discovery && discovery !== 'completed' && (key === 'unavailable' || key === 'unknownIdentity')) return null;
  return <p className="break-words text-xs leading-5 text-muted-foreground">{key ? t(`personaPreview.reference.notice.${key}`) : text}</p>;
}

export function ReferencePages({ sources }: { sources: PersonaReferenceSource[] }) {
  const { t } = useTranslation('onboarding');
  return (
    <ol className="space-y-2">
      {sources.map((source, index) => {
        const url = source.final_url || source.url;
        return (
          <li key={source.source_id} className="rounded-lg bg-muted/40 px-2.5 py-2 text-xs">
            <a href={url} target="_blank" rel="noreferrer"
              className="flex items-center justify-between gap-2 break-words font-medium text-primary hover:underline">
              <span className="min-w-0">[{index + 1}] {source.title || new URL(url).hostname}</span>
              <ExternalLink className="h-3.5 w-3.5 shrink-0" aria-hidden />
            </a>
            <div className="mt-1 flex flex-wrap gap-x-2 text-muted-foreground">
              <span className="break-all">{new URL(url).hostname}</span>
              {source.user_provided && <span>{t('personaPreview.reference.userProvided')}</span>}
              <span>{t(`personaPreview.reference.read.${source.fetch_status ?? 'unknown'}`)}</span>
              {source.truncated && <span>{t('personaPreview.reference.partial')}</span>}
            </div>
            {source.user_provided && source.final_url && source.final_url !== source.url &&
              <p className="mt-1 break-all text-muted-foreground">{source.url}</p>}
            {source.warnings.map((warning, i) => <ReferenceNotice key={i} text={warning} />)}
          </li>
        );
      })}
    </ol>
  );
}

function ReferenceList({ title, values }: { title: string; values?: string[] }) {
  if (!values?.length) return null;
  return (
    <section>
      <h5 className="font-semibold">{title}</h5>
      <ul className="mt-1 list-disc space-y-1 pl-4 text-muted-foreground">
        {values.map((value, i) => <li key={i}>{value}</li>)}
      </ul>
    </section>
  );
}

type Evidence = PersonaReferenceDossier['evidence'][number];

function linkedPages(claim: Evidence, sources: PersonaReferenceSource[]) {
  return (claim.citations ?? []).flatMap(({ source_id, excerpt }) => {
    const index = sources.findIndex(source => source.source_id === source_id && source.fetch_status === 'fetched');
    return index < 0 || !claim.source_ids.includes(source_id) ? [] : [{ index, excerpt }];
  });
}

export function PersonaReferenceSources({ dossier, descriptionOnly, onRefresh }: {
  dossier?: PersonaReferenceDossier | 'invalid';
  descriptionOnly?: boolean;
  onRefresh?: () => void;
}) {
  const { t } = useTranslation('onboarding');
  if (dossier === 'invalid') return <p role="alert" className="text-xs text-destructive">{t('personaPreview.reference.invalidDossier')}</p>;
  const identity = dossier?.canonical_identity;
  const sources = dossier?.sources ?? [];
  const matched = dossier?.identity_status === 'verified' && !dossier.identity_mismatch && !dossier.contradictions.length;
  const evidence = (dossier?.evidence ?? []).map((item) => {
    const citations = linkedPages(item, sources);
    const strong = matched && item.support === 'verified' && citations.length > 0 && citations.length === item.citations?.length;
    return { claim: item.claim, citations, support: strong ? 'verified' : item.support === 'event' ? 'event' : 'limited' };
  });
  const verifiedPages = new Set(evidence.filter(item => item.support === 'verified')
    .flatMap(item => item.citations.map(citation => citation.index)));
  const failed = sources.filter(source => source.fetch_status === 'failed').length;
  const status = dossier?.grounding_status;
  const discovery = dossier?.discovery_status;
  const summary = descriptionOnly ? 'sourcesDescription'
    : status === 'disabled' ? 'sourcesDisabled'
    : status === 'unavailable' && (!discovery || discovery === 'completed') ? 'sourcesUnavailable'
    : status === 'verified' && dossier?.sufficient && verifiedPages.size > 0
      ? dossier.research_level === 'identity' ? 'sourcesIdentity' : 'sourcesVerified'
    : status === 'insufficient' || status === 'verified' || dossier?.identity_mismatch ? 'sourcesInsufficient'
    : 'sourcesUnverified';
  return (
    <details data-testid="persona-reference-sources" className="rounded-lg border border-border/50 bg-background/60 px-3 py-2 text-xs">
      <summary className="cursor-pointer leading-5 text-foreground">
        <span>{t(`personaPreview.reference.${summary}`, { count: verifiedPages.size })}</span>
        {failed > 0 && <span className="ml-2 text-amber-700 dark:text-amber-400">
          {t('personaPreview.reference.failedCount', { count: failed })}
        </span>}
        <DiscoveryNotice status={discovery} />
      </summary>
      <div className="mt-2 max-h-[38vh] space-y-3 overflow-y-auto break-words border-t border-border/40 py-3 pr-1 leading-5">
        {identity && !dossier?.identity_mismatch && (
          <p className="font-semibold">{[identity.name, identity.work_title, identity.version, identity.context].filter(Boolean).join(' · ')}</p>
        )}
        {dossier?.warning && <ReferenceNotice text={dossier.warning} discovery={discovery} />}
        <ReferenceList title={t('personaPreview.reference.contradictions')} values={dossier?.contradictions} />
        {evidence.length > 0 && (
          <section>
            <h5 className="font-semibold">{t('personaPreview.reference.evidence')}</h5>
            {evidence.map(({ claim, citations, support }, i) => (
              <div key={i} className="mt-2">
                <span className="mr-2 rounded bg-muted px-1.5 py-0.5 text-muted-foreground">{t(`personaPreview.reference.support.${support}`)}</span>
                {claim}
                {citations.map(({ index, excerpt }, j) => (
                  <blockquote key={j} className="mt-1 border-l-2 pl-2 text-muted-foreground">[{index + 1}] {excerpt}</blockquote>
                ))}
              </div>
            ))}
          </section>
        )}
        <ReferenceList title={t('personaPreview.reference.unknowns')} values={dossier?.unknowns} />
        <ReferenceList title={t('personaPreview.reference.inferences')} values={dossier?.model_inferences} />
        <ReferenceList title={t('personaPreview.reference.adaptations')} values={dossier?.adaptations} />
        {sources.length > 0 && (
          <section>
            <h5 className="mb-1 font-semibold">{t('personaPreview.reference.pages')}</h5>
            <ReferencePages sources={sources} />
          </section>
        )}
        {onRefresh && (
          <button type="button" data-testid="persona-reference-refresh" onClick={onRefresh}
            className="flex items-center gap-1.5 rounded-md px-2 py-1.5 font-medium text-primary hover:bg-primary/10">
            <RefreshCw className="h-3.5 w-3.5" aria-hidden />
            {t('personaPreview.reference.refreshSources')}
          </button>
        )}
      </div>
    </details>
  );
}
