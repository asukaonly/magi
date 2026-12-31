import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowRight, BookOpen, Check, ExternalLink, Laptop, LockKeyhole } from 'lucide-react';
import {
  cancelReview, readReview, reviewFamilies, type ReviewFamily, type ReviewGrant, type ReviewView, type ReviewWindow,
} from '@/api/modules/timelineReview';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import { getRuntimeGeneration } from '@/runtime/config';

interface Props {
  period: ReviewWindow;
  scope: ReviewGrant;
  setScope: (scope: ReviewGrant) => void;
  onRead: () => void;
  onSelect: (token: string) => void;
}

function Grants({scope, setScope}: Pick<Props, 'scope' | 'setScope'>) {
  const {t} = useTranslation('app');
  const labels = {read: t('timeline.book.here'), share: t('timeline.book.model')};
  const toggle = (key: ReviewFamily, grant: keyof ReviewGrant, checked: boolean) => {
    const read = new Set(scope.read);
    const share = new Set(scope.share);
    if (checked) {
      read.add(key);
      if (grant === 'share') share.add(key);
    } else {
      share.delete(key);
      if (grant === 'read') read.delete(key);
    }
    setScope({read: reviewFamilies.filter(source => read.has(source)), share: reviewFamilies.filter(source => share.has(source))});
  };
  return <table className="w-full table-fixed text-sm">
    <thead className="text-xs text-muted-foreground">
      <tr>
        <th scope="col" className="py-2 text-left font-normal">{t('timeline.book.materials')}</th>
        {(['read','share'] as const).map(key => <th scope="col" key={key} className="w-[4.75rem] py-2 font-medium sm:w-28">
          {labels[key]}
        </th>)}
      </tr>
    </thead>
    <tbody className="divide-y divide-border/55 border-y border-border/70">
      {reviewFamilies.map(key => {
        const name = t('timeline.book.family.' + key);
        return <tr key={key}>
          <th scope="row" className="py-2 pr-2 text-left font-medium">
            <span className="grid items-baseline gap-x-3 gap-y-0.5 md:grid-cols-[6.5rem_minmax(0,1fr)]">
              <span>{name}</span>
              <span className="text-xs font-normal leading-5 text-muted-foreground">{t('timeline.book.fields.'+key)}</span>
            </span>
          </th>
          {(['read','share'] as const).map(grant => <td className="text-center" key={grant}>
            {key === 'git' && grant === 'share'
              ? <span className="text-xs text-muted-foreground">{t('timeline.book.onlyHere')}</span>
              : <label className="relative inline-grid size-10 cursor-pointer place-items-center">
                <input type="checkbox" className="peer sr-only" aria-label={t('timeline.book.allow',{name,grant:labels[grant]})}
                  checked={scope[grant].includes(key)} onChange={event => toggle(key,grant,event.currentTarget.checked)}/>
                <span className={cn('grid size-[18px] place-items-center rounded-[5px] border border-muted-foreground/60 text-transparent',
                  'peer-checked:border-primary peer-checked:bg-primary peer-checked:text-primary-foreground',
                  'peer-focus-visible:ring-2 peer-focus-visible:ring-ring peer-focus-visible:ring-offset-2')}>
                  <Check aria-hidden="true" strokeWidth={3} className="size-3.5"/>
                </span>
              </label>}
          </td>)}
        </tr>;
      })}
    </tbody>
  </table>;
}

export function ReviewSources({period, scope, setScope, onRead, onSelect}: Props) {
  const {t, i18n} = useTranslation('app');
  const [preview, setPreview] = useState<{scope:ReviewGrant; view?:ReviewView; expired?:boolean}>();
  const [retry, setRetry] = useState(0);
  const submitted = useRef<string>();
  useEffect(() => {
    setPreview(undefined);
    if (!scope.share.length) return;
    const controller = new AbortController();
    const generation = getRuntimeGeneration();
    let token: string | undefined;
    const revoke = () => {
      controller.abort();
      // Once confirmed, the reading owns cancellation of this operation.
      if (token && submitted.current !== token && generation === getRuntimeGeneration()) {
        void cancelReview(token).catch(() => undefined);
      }
      token = undefined;
    };
    const timer = window.setTimeout(() => {
      readReview(period, scope, {intent:'prepare'}, controller.signal).then(
        view => {
          token = view.offer?.token;
          if (controller.signal.aborted || generation !== getRuntimeGeneration()) revoke();
          else setPreview({scope,view});
        },
        () => { if (!controller.signal.aborted) setPreview({scope}); },
      );
    }, 180);
    const deadline = window.setTimeout(() => {
      revoke();
      setPreview({scope, expired:true});
    }, 280_000);
    return () => { revoke(); clearTimeout(timer); clearTimeout(deadline); };
  }, [period, scope, retry]);

  const current = preview?.scope === scope ? preview : undefined;
  const view = current?.view;
  const offer = view?.offer;
  const Receiver = offer?.local ? Laptop : ExternalLink;
  const included = view?.coverage.filter(row => scope.share.includes(row.family))
    .map(row => t('timeline.book.total',{source:t('timeline.book.family.'+row.family),n:row.shareable})).join(' · ');
  return <section aria-label={t('timeline.book.choose')}>
    <h2 className="font-editorial text-xl font-medium">{t('timeline.book.choose')}</h2>
    <p className="mb-3 mt-1.5 text-[13px] leading-5 text-muted-foreground">{t('timeline.book.scope')}</p>
    <Grants scope={scope} setScope={setScope}/>
    <div role="status" className="mt-4 text-[13px] leading-5 text-muted-foreground">
      {!scope.share.length
        ? <p className="flex items-start gap-2"><LockKeyhole className="mt-1 size-3.5 shrink-0"/>{t('timeline.book.noSend')}</p>
        : offer ? <div className="rounded-xl bg-muted/60 px-4 py-3">
          <p className="flex items-start gap-2 font-medium text-foreground">
            <Receiver className="mt-1 size-4 shrink-0"/>
            <span className="min-w-0 break-words">{t(offer.local ? 'timeline.book.local' : 'timeline.book.external',
              {name:offer.recipient, n:offer.count})}</span>
          </p>
          <p className="mt-1 flex flex-wrap gap-x-3">
            <span className="text-foreground/80">{included}</span>
            <span>{t('timeline.book.cost',{n:offer.estimated_tokens.toLocaleString(i18n.language)})}</span>
          </p>
          <p>{t('timeline.book.egress')}</p>
        </div> : !current ? t('timeline.book.checking') : <p>
          {current.expired ? t('timeline.album.expired') : t('timeline.book.block.'+(view?.blocked ?? 'unavailable'))}{' '}
          <button type="button" className="text-primary hover:underline" onClick={() => setRetry(value=>value+1)}>
            {t('timeline.review.retry')}
          </button>
        </p>}
    </div>
    <div className="mt-4 flex flex-wrap items-center gap-2">
      <Button size="sm" variant={scope.share.length ? 'outline' : 'default'} disabled={!scope.read.length} onClick={onRead}>
        <BookOpen className="size-4"/>{t('timeline.book.ruleRead')}
      </Button>
      {!!scope.share.length && <Button size="sm" disabled={!offer} onClick={() => {
        if (!offer) return;
        submitted.current = offer.token;
        onSelect(offer.token);
      }}>
        {t('timeline.book.send')}<ArrowRight className="size-4"/>
      </Button>}
    </div>
  </section>;
}
