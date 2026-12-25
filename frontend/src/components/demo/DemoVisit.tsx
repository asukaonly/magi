import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ArrowLeft } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/confirm-dialog';
import { PanelStatus } from '@/components/ui/panel-status';
import { startVisit, type Visit, type VisitSession } from '@/runtime/demo/visit';
import { DemoWorkspace } from './DemoWorkspace';
import type { DemoVisitProps, Destination } from './visit';

export default function DemoVisit({ onExit, returnToSetup = false }: DemoVisitProps) {
  const { t } = useTranslation('demo');
  const { t: setupT } = useTranslation('onboarding');
  const [confirmSetup, setConfirmSetup] = useState(false);
  const [generation, setGeneration] = useState(0);
  const [session, setSession] = useState<VisitSession>();
  const [phase, setPhase] = useState<'opening' | 'failed' | 'closing' | 'closeFailed'>('opening');
  const owner = useRef<Visit>();
  const leaving = useRef(false);
  const [cache] = useState(() => new QueryClient({
    // The private loopback server remains reachable without an internet connection.
    defaultOptions: { queries: { networkMode: 'always', retry: false, staleTime: Infinity, refetchOnWindowFocus: false } },
  }));

  useEffect(() => {
    let active = true;
    // Do not launch a second worker during the development effect probe.
    queueMicrotask(() => {
      if (!active || leaving.current) return;
      const visit = startVisit();
      owner.current = visit;
      void visit.ready.then(result => {
        if (active && !leaving.current) setSession(result);
      }).catch(() => {
        if (active && !leaving.current) {
          setPhase('failed');
          void visit.close().catch(() => { /* The exit action retries cleanup. */ });
        }
      });
    });
    function dispose() {
      active = false;
      cache.clear();
      void owner.current?.close().catch(() => { /* The native window owns final shutdown. */ });
      owner.current = undefined;
    }
    window.addEventListener('pagehide', dispose);
    return () => {
      window.removeEventListener('pagehide', dispose);
      dispose();
    };
  }, [generation, cache]);

  function leave(target: Destination | 'retry') {
    if (leaving.current) return;
    leaving.current = true;
    const visit = owner.current;
    setSession(undefined);
    setPhase('closing');
    cache.clear();
    void (visit?.close() ?? Promise.resolve()).then(() => {
      if (visit !== owner.current) return;
      if (target === 'retry') {
        leaving.current = false;
        setPhase('opening');
        setGeneration(previous => previous + 1);
      } else onExit(target);
    }).catch(() => {
      if (visit !== owner.current) return;
      leaving.current = false;
      setPhase('closeFailed');
    });
  }

  function requestExit(target: Destination) {
    if (target === 'location' && !returnToSetup && phase !== 'closeFailed') setConfirmSetup(true);
    else leave(target);
  }

  const closing = phase === 'closing';
  return <>
    {session ? (
      <QueryClientProvider client={cache}>
        <DemoWorkspace session={session} returnToSetup={returnToSetup} onExit={requestExit} restart={() => leave('retry')} />
      </QueryClientProvider>
    ) : <main className="absolute inset-0 flex flex-col items-center justify-center gap-4 bg-[hsl(var(--chat-surface))] p-6">
      <p className="text-sm text-muted-foreground">{t('sample')}</p>
      <h1 className="font-editorial text-3xl font-semibold">{t(closing || phase === 'closeFailed' ? 'exit' : 'opening.title')}</h1>
      {phase === 'opening' || closing
        ? <PanelStatus loading className="py-2" message={t(`opening.${phase}`)} />
        : <p role="alert" className="text-sm">{t(`opening.${phase}`)}</p>}
      <div className="flex flex-wrap gap-2">
        {!returnToSetup && <Button variant="ghost" onClick={() => leave('welcome')} disabled={closing}><ArrowLeft className="size-4" />{t('back')}</Button>}
        {phase === 'failed' && <Button onClick={() => leave('retry')}>{t('retry')}</Button>}
        <Button variant="outline" onClick={() => requestExit('location')} disabled={closing}>
          {returnToSetup ? setupT('sampleVisit.resume') : t('setup')}
        </Button>
      </div>
    </main>}
    <ConfirmDialog open={confirmSetup} title={setupT('sampleVisit.startTitle')}
      description={setupT('sampleVisit.startDescription')}
      confirmLabel={setupT('welcome.getStarted')} cancelLabel={setupT('sampleVisit.stay')}
      onCancel={() => setConfirmSetup(false)}
      onConfirm={() => { setConfirmSetup(false); leave('location'); }} />
  </>;
}
