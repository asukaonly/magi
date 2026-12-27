import { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import {
  experienceApi, type Chapter, type ExperienceDetail,
} from '@/api/modules/timelineExperiences';
import { useAppNavigate } from '@/hooks/useAppNavigate';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { timelineMediaRevision, useTimelineMediaRevision } from '@/components/media/timelineMediaAccess';
import { useTimelineInvalidation } from '@/hooks/useTimelineInvalidation';
import { useTimelineState } from '@/components/timeline/experiences/navigation';
import { useEditorNavigation } from '@/components/timeline/experiences/useEditorNavigation';
import { writeError } from '@/components/timeline/experiences/useStartDraft';

// Store only changed fields. Untouched personal text always comes from the current authorized read.
type AnnotationEdit = {
  revision: string;
  structure: number;
  title?: string;
  note?: string;
};
type ChapterEdit = {revision: number; rows: Chapter[]};
type Mutation = () => Promise<ExperienceDetail | 'refresh' | 'leave' | 'queued'>;
type Failure = ReturnType<typeof writeError> | 'editInterrupted';

export function useExperienceEditor(id: string, hidden: boolean) {
  const {t} = useTranslation('app');
  const {calendar, eventId} = useTimelineState();
  const navigate = useAppNavigate();
  const begin = useRequestOwner();
  const mediaRevision = useTimelineMediaRevision();
  const [verifiedRevision, setVerifiedRevision] = useState<number>();
  const [item, setItem] = useState<ExperienceDetail>();
  const [editing, setEditing] = useState<AnnotationEdit>();
  const [chapters, setChapters] = useState<ChapterEdit>();
  const [confirm, setConfirm] = useState(false);
  const [error, setError] = useState<Failure>();
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const writing = useRef(false);
  const redacted = useRef(false);
  const failedWrite = useRef<Mutation>();
  const cancel = useCallback(() => {
    failedWrite.current = undefined;
    setEditing(undefined); setChapters(undefined); setConfirm(false); setError(undefined);
  }, []);
  const reset = useCallback(() => {
    begin('read'); begin('write');
    writing.current = false; redacted.current = false;
    cancel(); setItem(undefined); setBusy(false); setLoading(true);
  }, [begin, cancel]);

  const load = useCallback(async () => {
    if (writing.current) return;
    const current = begin('read');
    const revision = timelineMediaRevision();
    try {
      const next = await experienceApi.get(id, hidden, eventId);
      if (!current()) return;
      if (redacted.current) {
        // Never resurrect a revoked chapter or text derived from withdrawn records.
        setChapters(local => local?.revision === next.structure_revision ? local : undefined);
        setEditing(local => local?.structure === next.structure_revision && local.revision === next.annotation_revision ? local : undefined);
        redacted.current = false;
      }
      setVerifiedRevision(revision);
      setItem(next);
      setError(previous => previous === 'editInterrupted' || previous === 'unavailable' || (!failedWrite.current && previous === 'failed') ? undefined : previous);
      return true;
    } catch (err) {
      if (!current()) return;
      const kind = writeError(err);
      if (kind === 'unavailable') {
        reset(); setLoading(false); setError(kind);
      } else {
        setError(previous => previous ?? (redacted.current ? kind : 'editInterrupted'));
      }
    } finally { if (current()) setLoading(false); }
  }, [begin, id, hidden, eventId, reset]);

  useEffect(() => {void load();}, [load]);
  useTimelineInvalidation((reason, resource) => {
    if (reason === 'reset') {reset(); return;}
    redacted.current = true;
    begin('read'); failedWrite.current = undefined;
    // Plugin refreshes may withdraw media. Suspend tickets immediately, keeping the
    // editor and its sheet mounted until both the membership and account checks settle.
    setVerifiedRevision(undefined);
    if (resource !== 'plugins') setItem(undefined);
    setConfirm(false); setLoading(true); setError(undefined);
    void load();
  }, { includePlugins: true });
  useCenterRefresh(load, ['timeline', 'memory', 'sources', 'chat', 'plugins']);
  useEffect(() => {setConfirm(false);}, [item?.structure_revision, item?.annotation_revision, item?.decision_revision]);
  useEffect(() => {
    if (item?.review_status !== 'queued' || busy || editing || chapters || confirm) return;
    const timer = window.setTimeout(() => void load(), 3000);
    return () => window.clearTimeout(timer);
  }, [item, busy, editing, chapters, confirm, load]);
  useEditorNavigation(
    () => writing.current || !!editing || !!chapters,
    () => !writing.current && window.confirm(t('timeline.curate.leaveUnsaved')),
  );

  const write = async (mutation: Mutation) => {
    if (writing.current || redacted.current) return;
    writing.current = true;
    const current = begin('write');
    begin('read');
    setBusy(true); setError(undefined); setConfirm(false);
    failedWrite.current = undefined;
    try {
      const next = await mutation();
      if (!current()) return;
      cancel();
      if (next === 'leave') {
        writing.current = false;
        navigate(calendar ? '/timeline' : '/timeline/experiences', {replace:true, state:{calendar}});
      } else if (next === 'refresh' || next === 'queued') {
        if (next === 'queued') toast.success(t('timeline.curate.queued'));
        setItem(undefined); setLoading(true); writing.current = false;
        await load();
      } else if (!redacted.current) {
        // Annotation responses have no linked record or review preview. Keep the
        // current reader mounted until its complete projection is available.
        if (eventId || item?.review_preview || item?.review_status === 'queued') {
          writing.current = false;
          await load();
        } else setItem(next);
      }
    } catch (err) {
      if (!current()) return;
      const kind = writeError(err);
      if (kind === 'unavailable') {reset(); setLoading(false);}
      else if (kind === 'failed' && !redacted.current) failedWrite.current = mutation;
      else if (kind === 'conflict') {
        writing.current = false;
        if (!await load() || !current()) return;
      }
      setError(kind);
    } finally {
      if (current()) {
        writing.current = false; setBusy(false);
        if (redacted.current) void load();
      }
    }
  };

  const markChanged = () => {
    setConfirm(false);
    failedWrite.current = undefined;
    setError(previous => previous === 'conflict' ? previous : undefined);
  };
  const editAnnotation = (patch: Pick<AnnotationEdit, 'title' | 'note'>) => {
    if (!item || writing.current || chapters) return;
    markChanged();
    setEditing({...editing, revision:editing?.revision ?? item.annotation_revision,
      structure:editing?.structure ?? item.structure_revision, ...patch});
  };
  const editChapters = (rows?: Chapter[]) => {
    if (!item || writing.current || editing) return;
    if (!rows) { cancel(); return; }
    markChanged();
    setChapters({revision:chapters?.revision ?? item.structure_revision, rows});
  };
  const annotationConflict = !!editing && editing.revision !== item?.annotation_revision;
  const chapterConflict = !!chapters && chapters.revision !== item?.structure_revision;
  const conflict = annotationConflict || chapterConflict || error === 'conflict';
  const reload = () => {cancel(); void load();};
  const retry = () => {
    if (failedWrite.current) void write(failedWrite.current);
    else void load();
  };
  const continueEditing = () => {
    if (!item) return;
    if (editing) setEditing({...editing, revision:item.annotation_revision, structure:item.structure_revision});
    if (chapters) {
      const removed = new Set(item.excluded_event_ids);
      const rows = chapters.rows.map(chapter => ({
        ...chapter, event_ids:chapter.event_ids.filter(eventId => !removed.has(eventId)),
      }));
      setChapters({revision:item.structure_revision, rows});
    }
    failedWrite.current = undefined; setError(undefined);
  };

  return {
    item, editing, chapters, editAnnotation, editChapters, busy, loading, error, conflict,
    mediaPending: mediaRevision < 0 || verifiedRevision !== mediaRevision,
    chapterConflict, confirm, setConfirm, write, retry, reload, cancel, continueEditing,
  };
}
