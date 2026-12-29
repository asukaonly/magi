import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { importMonths } from '@/api/modules/timelineAlbum';
import type { CalendarReturn } from '@/components/timeline/experiences/navigation';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from '@/components/ui/dialog';
import { useTimelineInvalidation } from '@/hooks/useTimelineInvalidation';
import { parsePeriodInputValue } from '@/domain/timeline/calendarWindow';

export function ImportAlbumButton({jobId}: {jobId:string}) {
  const {t,i18n} = useTranslation('app');
  const [open,setOpen] = useState(false);
  const [page,setPage] = useState<Awaited<ReturnType<typeof importMonths>> | null>();
  const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  useTimelineInvalidation(() => {setOpen(false);setPage(undefined);});
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    importMonths(jobId,timezone,controller.signal).then(
      view => {if (!controller.signal.aborted) setPage(view);},
      () => {if (!controller.signal.aborted) setPage(null);},
    );
    return () => controller.abort();
  },[jobId,open,timezone]);

  return <Dialog open={open} onOpenChange={value => {setPage(undefined);setOpen(value);}}>
    <DialogTrigger asChild>
      <Button type="button" size="sm" variant="ghost">{t('timeline.album.fromBatch')}</Button>
    </DialogTrigger>
    <DialogContent>
      <DialogHeader>
        <DialogTitle>{t('timeline.album.chooseMonth')}</DialogTitle>
        <DialogDescription>{t('timeline.album.dated')}</DialogDescription>
      </DialogHeader>
      {page === undefined ? <p role="status">{t('common.loading')}</p> :
        page === null ? <p role="alert">{t('timeline.curate.unavailable')}</p> :
          <>
            {page.partial && <p role="status">{t('timeline.find.partial')}</p>}
            {!page.months.length && <p>{t('timeline.album.noDated')}</p>}
            <div className="grid max-h-[45vh] grid-cols-2 gap-2 overflow-y-auto">
              {page.months.map(month => {
                const start = parsePeriodInputValue('month',month);
                if (start === null) return null;
                const calendar:CalendarReturn = {
                  scale:'month', start, moment:start, importJobId:jobId, trail:[], scrollTop:0, timezone,
                };
                return <Link key={month} to="/timeline" state={{calendar}}
                  className="rounded-lg border border-border px-3 py-3 text-center text-sm hover:bg-muted">
                  {new Date(start*1000).toLocaleDateString(i18n.language,{month:'long',year:'numeric'})}
                </Link>;
              })}
            </div>
          </>}
    </DialogContent>
  </Dialog>;
}
