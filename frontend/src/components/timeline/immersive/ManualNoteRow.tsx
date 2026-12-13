import { useState } from "react";
import { Feather, Pencil, Trash2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import { type ManualEntry, type MoodValence, weatherEmoji } from "@/api/modules/manualEntries";
import { ProtectedImage } from "@/components/media/ProtectedImage";
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { renderRichTextHtml } from "@/components/timeline/manual-entries/renderRichText";
import { resolveTimelineAssetUrl } from "@/utils/timelineAssetUrl";
import { formatClock } from "./scene-presentation";

const MOOD_EMOJI: Record<MoodValence, string> = { warm: "😌", bright: "😊", neutral: "😐", cool: "😔", tense: "😣" };

interface Props {
  entry: ManualEntry;
  hour?: boolean;
  pendingDraft?: boolean;
  onAround?: (eventId: string) => void;
  onOrganizeExperience?: (ids: string[]) => void;
  onEdit?: (entry: ManualEntry) => void;
  onDelete?: (entryId: string) => void;
}

export function ManualNoteRow({ entry, hour, onEdit, onDelete, pendingDraft, onAround, onOrganizeExperience }: Props) {
  const { t } = useTranslation("app");
  const [allImages, setAllImages] = useState(false);
  const eventId = entry.l1_event_id;
  const weather = entry.weather ? weatherEmoji(entry.weather.code) : null;
  return (
    <article data-testid={hour ? "hour-manual-entry" : undefined} id={eventId ? `manual-${eventId}` : undefined} tabIndex={-1} className="group my-2 rounded-lg bg-muted/45 px-3 py-4 wrap-anywhere focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring">
      <div className="flex flex-wrap items-center gap-2 text-[13px] text-muted-foreground">
        <span className="tabular-nums">{formatClock(entry.event_at)}</span>
        <Feather className="h-3.5 w-3.5 text-primary" aria-hidden />
        <span>{t("timeline.manualEntry.groupLabel")}</span>
        {entry.mood ? (
          <span
            className="text-[13px] leading-none"
            title={t(`timeline.manualEntry.moods.${entry.mood}`, {
              defaultValue: entry.mood,
            })}
          >
            {MOOD_EMOJI[entry.mood]}
          </span>
        ) : null}
        {weather && entry.weather ? (
          <span
            className="inline-flex items-center gap-0.5 tabular-nums"
            aria-label={`${Math.round(entry.weather.temp_c)}°C`}
          >
            <span aria-hidden="true">{weather}</span>
            {Math.round(entry.weather.temp_c)}°
          </span>
        ) : null}
        {entry.location_label ? <span className="truncate">· {entry.location_label}</span> : null}
        <div className="ml-auto flex items-center gap-1 opacity-100 transition-opacity duration-200 sm:opacity-0 sm:group-hover:opacity-100 sm:group-focus-within:opacity-100">
          {onEdit ? (
            <button
              type="button"
              onClick={() => onEdit(entry)}
              className="flex h-7 w-7 items-center justify-center rounded-sm outline-hidden transition-colors hover:bg-background hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
              aria-label={t("timeline.manualEntry.editAction", { defaultValue: "编辑" })}
            >
              <Pencil className="h-3.5 w-3.5" />
            </button>
          ) : null}
          {onDelete && <Dialog>
            <DialogTrigger asChild>
              <button type="button" aria-label={t("timeline.manualEntry.deleteAction")}
                className="flex h-8 w-8 items-center justify-center rounded-sm hover:bg-background hover:text-destructive focus-visible:ring-2 focus-visible:ring-ring">
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </DialogTrigger>
            <DialogContent className="max-w-sm">
              <DialogHeader>
                <DialogTitle>{t('timeline.manualEntry.confirmDelete')}</DialogTitle>
                <DialogDescription>
                  {new Date(entry.event_at * 1000).toLocaleString()}
                  {entry.attachments.length > 0 && <span> · {t('timeline.readDay.images', {count: entry.attachments.length})}</span>}
                  <span className="mt-2 line-clamp-3 wrap-anywhere">{entry.body}</span>
                </DialogDescription>
              </DialogHeader>
              <DialogFooter>
                <DialogClose asChild><Button variant="outline">{t("common.cancel")}</Button></DialogClose>
                <DialogClose asChild>
                  <Button variant="destructive" onClick={() => onDelete(entry.entry_id)}>{t("timeline.manualEntry.deleteAction")}</Button>
                </DialogClose>
              </DialogFooter>
            </DialogContent>
          </Dialog>}
        </div>
      </div>
      {entry.body_doc ? (
        <div
          className="rich-text-content mt-2 text-[15px] leading-7 text-foreground"
          dangerouslySetInnerHTML={{
            __html: renderRichTextHtml(entry.body_doc, entry.body),
          }}
        />
      ) : (
        <p className="mt-2 whitespace-pre-wrap text-[15px] leading-7 text-foreground">
          {entry.body}
        </p>
      )}
      {eventId && <div className="mt-3 flex gap-4 text-xs text-primary">
        {onAround && <button type="button" onClick={() => onAround(eventId)}>{t('timeline.find.around')}</button>}
        {onOrganizeExperience && <button type="button" disabled={pendingDraft} onClick={() => onOrganizeExperience([eventId])}>
          {t('timeline.immersive.scene.relation.organize')}
        </button>}
      </div>}
      {entry.attachments.length > 0 ? (
        <div className="mt-4 flex flex-wrap gap-2">
          {entry.attachments.slice(0, allImages ? undefined : 4).map((assetRef, index) => {
            const assetUrl = resolveTimelineAssetUrl(assetRef);
            const label = t("timeline.manualEntry.attachmentAlt") + " " + (index + 1);
            return assetUrl && <Dialog key={assetRef}>
              <DialogTrigger asChild>
                <button type="button" aria-label={label}
                  className="h-16 w-20 overflow-hidden rounded-sm outline-hidden hover:opacity-85 focus-visible:ring-2 focus-visible:ring-ring">
                  <ProtectedImage src={assetUrl} alt="" className="h-full w-full object-cover" loading="lazy" />
                </button>
              </DialogTrigger>
              <DialogContent className="max-w-[95vw] p-10" aria-describedby={undefined}>
                <DialogTitle className="sr-only">{label}</DialogTitle>
                <ProtectedImage src={assetUrl} alt={label} eager className="mx-auto max-h-[80vh] max-w-full object-contain" />
              </DialogContent>
            </Dialog>;
          })}
          {!allImages && entry.attachments.length > 4 && (
            <button type="button" onClick={() => setAllImages(true)} className="h-16 px-2 text-sm text-primary hover:underline">
              +{entry.attachments.length - 4}
            </button>
          )}
        </div>
      ) : null}
    </article>
  );
}
