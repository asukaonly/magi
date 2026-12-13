import React from "react";
import { useTranslation } from "react-i18next";

import type { ManualEntry } from "@/api/modules/manualEntries";
import type { TimelineViewportResponse } from "@/api/modules/timeline";

import { ManualNoteRow } from './ManualNoteRow';
import { sceneTitle } from './scene-presentation';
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

function formatHourMinute(sec: number): string {
  const d = new Date(sec * 1000);
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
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
        return (
          <div
            key={ev.event_id} id={`hour-${ev.event_id}`} tabIndex={-1}
            className="grid grid-cols-[3rem_minmax(0,1fr)] gap-3 px-2 py-3 sm:grid-cols-[6.5rem_minmax(0,1fr)]"
          >
            <div className="pt-0.5 text-xs tabular-nums text-muted-foreground">
              {formatHourMinute(ev.timestamp)}
            </div>
            <div>
              <div className="flex items-start gap-2 text-sm font-medium text-foreground">
                <SourceIcon sourceType={ev.source_type} className="mt-0.5 shrink-0"/>
                <span className="wrap-anywhere">{ev.title || ev.summary}</span>
              </div>
              <p className="mt-1 wrap-anywhere text-xs text-muted-foreground">{observationLabel(ev.source_type, ev.timestamp, t)}</p>
              <div className="my-1 flex gap-3 text-xs text-primary">
                {onAround && <button onClick={() => { onFocusMoment?.(ev.timestamp, ev.event_id); onAround(ev.event_id); }}>{t('timeline.find.around')}</button>}
                {onOrganize && <button onClick={() => onOrganize(ev.event_id)}>{t('timeline.immersive.scene.relation.organize')}</button>}
              </div>
              {ev.title && ev.summary && ev.summary !== ev.title && (
                <div className="mt-1 wrap-anywhere text-xs text-muted-foreground">{ev.summary}</div>
              )}
            </div>
          </div>
        );
      })}
      {!viewport.raw_events?.length && clusters.map((c) => (
        <div
          key={c.block_id}
          className="grid grid-cols-[3rem_minmax(0,1fr)] gap-3 px-2 py-3 sm:grid-cols-[6.5rem_minmax(0,1fr)]"
        >
          <div className="pt-0.5 text-xs tabular-nums text-muted-foreground">
            {formatHourMinute(c.time_start)}
            <span className="opacity-60"> – {formatHourMinute(c.time_end)}</span>
          </div>
          <div>
            <div className="text-sm text-foreground">{sceneTitle(c, labelForSource(c.source_types?.[0] || 'memory', t))}</div>
            {c.summary && (
              <div className="mt-1 wrap-anywhere text-xs text-muted-foreground">{c.summary}</div>
            )}
          </div>
        </div>
      ))}
    </div>
  );
};
