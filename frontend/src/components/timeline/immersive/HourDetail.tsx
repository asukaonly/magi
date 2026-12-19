import React from "react";
import { useTranslation } from "react-i18next";

import type { ManualEntry } from "@/api/modules/manualEntries";
import type { TimelineViewportResponse } from "@/api/modules/timeline";

import { ManualNoteRow } from './ManualNoteRow';
import { formatClock, readableText, recordDetail, sceneBody, sceneTitle } from './scene-presentation';
import { labelForSource, observationLabel, SourceIcon } from './SourceIcon';

interface HourDetailProps {
  viewport: TimelineViewportResponse;
  notesReady?: boolean;
  manualEntries?: ManualEntry[];
  onFocusMoment?: (timestamp:number, eventId:string) => void;
  onAround?: (eventId: string) => void;
  onOrganize?: (eventId: string) => void;
  onEditManualEntry?: (entry: ManualEntry) => void;
  onDeleteManualEntry?: (entryId: string) => void;
}

/** At hour scale, show each accessible observation at its own local time. */
export const HourDetail: React.FC<HourDetailProps> = ({
  viewport,
  manualEntries = [], notesReady = true, onFocusMoment, onAround, onOrganize,
  onEditManualEntry,
  onDeleteManualEntry,
}) => {
  const { t } = useTranslation("app");
  const clusters = viewport.clusters ?? [];
  const notes = manualEntries.filter(entry => !entry.deleted_at);
  const noteIds = new Set(notes.map(entry => entry.l1_event_id));
  const rows = [
    ...notes.map(entry => ({time:entry.event_at, entry})),
    ...(viewport.raw_events ?? []).filter(ev => !noteIds.has(ev.event_id)).map(ev => ({time:ev.timestamp, ev})),
  ].sort((a,b) => a.time - b.time);

  if (clusters.length === 0 && rows.length === 0) {
    if (!notesReady) return null;
    return (
      <div className="flex h-[200px] items-center justify-center text-sm text-muted-foreground">
        {t("timeline.immersive.hourEmpty", { defaultValue: "这个小时没什么动静。" })}
      </div>
    );
  }

  return (
    <div className="mx-auto w-full max-w-[1180px] divide-y divide-border/30 px-5 py-5 sm:px-8 lg:px-10">
      {rows.map(row => {
        if ('entry' in row) {
          const {entry} = row;
          return <ManualNoteRow key={entry.entry_id} hour entry={entry}
            onEdit={onEditManualEntry} onDelete={onDeleteManualEntry}
            onAround={onAround && (id => { onFocusMoment?.(entry.event_at, id); onAround(id); })} onOrganizeExperience={onOrganize && (ids => onOrganize(ids[0]))} />;
        }
        const {ev} = row;
        const source = observationLabel(ev.source_type, ev.timestamp, t);
        const title = readableText(ev.title) || readableText(ev.summary) || source;
        const detail = recordDetail(title, ev.summary, ev.source_type);
        return (
          <div
            key={ev.event_id} id={`hour-${ev.event_id}`} tabIndex={-1}
            className="grid grid-cols-[3rem_minmax(0,1fr)] gap-3 px-2 py-3 sm:grid-cols-[6.5rem_minmax(0,1fr)]"
          >
            <div className="pt-0.5 text-xs tabular-nums text-muted-foreground">
              {formatClock(ev.timestamp)}
            </div>
            <div className="min-w-0">
              <div className="flex items-start gap-2 text-[15px] font-medium leading-6">
                <SourceIcon sourceType={ev.source_type} className="mt-1 shrink-0"/>
                <span className="min-w-0 wrap-anywhere">{title}</span>
              </div>
              {detail && <p className="mt-1 text-sm leading-6 wrap-anywhere text-foreground/80">{detail}</p>}
              <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-[13px] text-muted-foreground">
                {title !== source && <span>{source}</span>}
                {onAround && <button type="button" className="py-1 text-primary hover:underline"
                  onClick={() => { onFocusMoment?.(ev.timestamp, ev.event_id); onAround(ev.event_id); }}>{t('timeline.find.around')}</button>}
                {ev.archived && <span>{t('timeline.find.archived')}</span>}
                {onOrganize && !ev.archived && <button type="button" className="py-1 hover:text-foreground hover:underline"
                  onClick={() => onOrganize(ev.event_id)}>{t('timeline.immersive.scene.relation.organize')}</button>}
              </div>
            </div>
          </div>
        );
      })}
      {!viewport.raw_events?.length && clusters.map((c) => {
        const title = sceneTitle(c, labelForSource(c.source_types?.[0] || 'memory', t));
        const detail = sceneBody(c, title);
        return (
          <div
            key={c.block_id}
            className="grid grid-cols-[3rem_minmax(0,1fr)] gap-3 px-2 py-3 sm:grid-cols-[6.5rem_minmax(0,1fr)]"
          >
            <div className="pt-0.5 text-xs tabular-nums text-muted-foreground">
              {formatClock(c.time_start)}
              <span className="opacity-60 dark:opacity-100"> – {formatClock(c.time_end)}</span>
            </div>
            <div>
              <div className="text-sm text-foreground">{title}</div>
              {detail && (
                <div className="mt-1 wrap-anywhere text-xs text-muted-foreground">{detail}</div>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
};
