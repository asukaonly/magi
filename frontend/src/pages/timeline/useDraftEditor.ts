import { useCallback, useEffect, useRef, useState } from 'react';
import { toast } from 'sonner';
import i18n from '@/i18n';
import { experienceApi, type Draft, type DraftEdits } from '@/api/modules/timelineExperiences';
import { useAppNavigate } from '@/hooks/useAppNavigate';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { useTimelineInvalidation } from '@/hooks/useTimelineInvalidation';
import { experiencePath, useTimelineState } from '@/components/timeline/experiences/navigation';
import { useEditorNavigation } from '@/components/timeline/experiences/useEditorNavigation';
import { writeError } from '@/components/timeline/experiences/useStartDraft';

type EndAction = 'commit' | 'save' | 'discard';
type Job = {edits: DraftEdits; key: string} | {file: File};
type Problem = ReturnType<typeof writeError>;
interface Session {
  server: Draft;
  pending: DraftEdits;
  jobs: Job[];
  queue: Promise<void>;
  timer?: number;
  error?: Problem;
  retryEnd?: EndAction;
  writing: number;
  closing: boolean;
  redacted: boolean;
  resumeOnRead?: boolean;
}

function dirty(owner: Session) {
  return !!(owner.jobs.length || Object.keys(owner.pending).length || owner.writing || owner.retryEnd);
}

function preview(owner: Session) {
  let result = owner.server;
  for (const job of owner.jobs) if ('edits' in job) result = {...result, ...job.edits};
  return {...result, ...owner.pending};
}

function checkingTarget(owner: Session) {
  return 'target_experience_id' in owner.pending ||
    owner.jobs.some(job => 'edits' in job && 'target_experience_id' in job.edits);
}

export function draftSelection(draft: Draft) {
  const existing = new Set(draft.target_members.existing);
  const excluded = new Set(draft.target_members.excluded);
  const selected = new Set(draft.event_ids.filter(id => !existing.has(id) && !excluded.has(id)));
  return {existing, excluded, selected};
}

function recoverableText(owner: Session) {
  if (owner.error !== 'conflict' || owner.redacted || owner.server.target_experience_id) return;
  let edits: DraftEdits = {};
  for (const job of owner.jobs) {
    if ('file' in job) return;
    edits = {...edits, ...job.edits};
  }
  edits = {...edits, ...owner.pending};
  const keys = Object.keys(edits);
  if (keys.length && keys.every(key => key === 'title' || key === 'user_note')) return edits;
}

export function useDraftEditor(id: string) {
  const {calendar, fromExperience} = useTimelineState();
  const navigate = useAppNavigate();
  const begin = useRequestOwner(id);
  const [draft, setDraft] = useState<Draft>();
  const [error, setError] = useState<Problem>();
  const [saving, setSaving] = useState(false);
  const [closing, setClosing] = useState(false);
  const [confirmDiscard, setConfirmDiscard] = useState(false);
  const session = useRef<Session>();

  const reset = useCallback(() => {
    begin('read');
    window.clearTimeout(session.current?.timer);
    session.current = undefined;
    setDraft(undefined); setClosing(false); setSaving(false); setConfirmDiscard(false); setError(undefined);
  }, [begin]);

  const load = useCallback(async (mode: 'refresh' | 'reload' | 'recover' = 'refresh') => {
    const previous = session.current;
    if (previous?.writing || previous?.closing) return;
    const edits = previous && mode === 'recover' ? recoverableText(previous) : undefined;
    if (mode === 'recover' && !edits) return;
    const current = begin('read');
    try {
      const fresh = await experienceApi.draft(id);
      if (!current() || session.current !== previous) return;
      if (mode !== 'reload' && previous && (dirty(previous) || previous.error)) {
        const readable = new Set(fresh.evidence.map(row => row.event_id));
        if (previous.server.evidence.some(row => !readable.has(row.event_id))) {
          reset(); setError('unavailable'); return;
        }
        previous.redacted = false;
        if (edits) {
          if (fresh.target_experience_id) {
            toast.error(i18n.t('timeline.curate.targetChanged'));
            return;
          }
          // Bind only text to the new revision. Never replay a save or a commit.
          previous.server = fresh;
          previous.pending = edits;
          previous.jobs = [];
          previous.retryEnd = undefined;
          previous.error = undefined;
          previous.resumeOnRead = false;
          setDraft(preview(previous)); setError(undefined); setConfirmDiscard(false);
          return;
        }
        if (fresh.revision !== previous.server.revision) {
          previous.error = 'conflict';
          window.clearTimeout(previous.timer);
          previous.timer = undefined;
          setSaving(false);
        }
        // Restore local edits only after authorizing the complete draft again.
        previous.server = fresh;
        setDraft(preview(previous));
        setError(previous.error);
        return;
      }
      session.current = {
        server:fresh, pending:{}, jobs:[], queue:Promise.resolve(), writing:0, closing:false, redacted:false,
      };
      setDraft(fresh); setError(undefined); setSaving(false); setConfirmDiscard(false);
    } catch (err) {
      if (!current()) return;
      const kind = writeError(err);
      if (kind === 'unavailable') reset();
      else if (previous && !previous.redacted) {
        if (mode !== 'refresh') toast.error(i18n.t('timeline.curate.editInterrupted'));
        return;
      }
      setError(kind);
    }
  }, [begin, id, reset]);

  useEffect(() => {
    void load();
    return () => {
      window.clearTimeout(session.current?.timer);
      session.current = undefined;
    };
  }, [load]);
  useCenterRefresh(() => load(), ['memory', 'timeline', 'sources', 'chat']);
  useTimelineInvalidation(reason => {
    if (reason === 'reset') {reset(); return;}
    begin('read');
    const owner = session.current;
    if (owner) {
      owner.redacted = true;
      owner.resumeOnRead = true;
      window.clearTimeout(owner.timer);
      owner.timer = undefined;
    }
    setSaving(false); setDraft(undefined); setConfirmDiscard(false); setError(undefined);
    void load();
  });

  // Keep the exact failed operation in front, including its idempotency key or file.
  const flush = useCallback((owner: Session, file?: File) => {
    if (owner !== session.current || owner.redacted || owner.error) return owner.queue;
    owner.resumeOnRead = false;
    window.clearTimeout(owner.timer);
    owner.timer = undefined;
    begin('read');
    if (Object.keys(owner.pending).length) {
      owner.jobs.push({edits:owner.pending, key:crypto.randomUUID()});
      owner.pending = {};
    }
    if (file) owner.jobs.push({file});
    owner.writing++;
    setSaving(true);
    owner.queue = owner.queue.then(async () => {
      while (owner === session.current && !owner.error && !owner.redacted && owner.jobs.length) {
        const job = owner.jobs[0];
        try {
          owner.server = 'file' in job
            ? await experienceApi.draftCover(owner.server, job.file)
            : await experienceApi.editDraft(owner.server, job.edits, job.key);
          owner.jobs.shift();
          if (owner === session.current && !owner.redacted) setDraft(preview(owner));
        } catch (err) {
          if (owner !== session.current) return;
          const kind = writeError(err);
          if (kind === 'unavailable') reset();
          else {
            owner.error = kind;
            window.clearTimeout(owner.timer);
            owner.timer = undefined;
            if (kind === 'invalid') {
              owner.jobs.shift();
              if ('edits' in job) {
                // A slower rejected edit must never overwrite newer queued input.
                let edits = job.edits;
                for (const next of owner.jobs) if ('edits' in next) edits = {...edits, ...next.edits};
                owner.jobs = owner.jobs.filter(next => 'file' in next);
                owner.pending = {...edits, ...owner.pending};
              }
              owner.retryEnd = undefined;
            }
          }
          setError(kind);
        }
      }
    }).finally(() => {
      owner.writing--;
      if (owner === session.current && !owner.writing) {
        if (!owner.timer) setSaving(false);
        if (owner.redacted && !owner.closing) void load();
      }
    });
    return owner.queue;
  }, [begin, load, reset]);

  useEffect(() => {
    const owner = session.current;
    if (draft && owner?.resumeOnRead && !owner.redacted && !owner.error && !owner.closing && dirty(owner)) {
      void flush(owner);
    }
  }, [draft, flush]);

  const change = (changes: DraftEdits, now = false) => {
    const owner = session.current;
    if (!owner || owner.closing || owner.redacted) return;
    if (owner.error === 'invalid' || changes.manual) {
      owner.error = undefined; owner.retryEnd = undefined; setError(undefined);
    }
    if (owner.error) return;
    owner.pending = {...owner.pending, ...changes};
    setDraft(preview(owner));
    window.clearTimeout(owner.timer);
    if (now) {void flush(owner); return;}
    owner.timer = window.setTimeout(() => {void flush(owner);}, 350);
    setSaving(true);
  };

  const finish = async (operation: EndAction | 'leave') => {
    const owner = session.current;
    if (!owner || owner.closing || owner.redacted) return false;
    if (operation === 'discard' && owner.error === 'invalid') {
      owner.error = undefined;
      owner.pending = {};
      owner.jobs = [];
      setError(undefined);
    }
    if (owner.error) return false;
    if (operation === 'commit') {
      if (checkingTarget(owner)) return false;
      const draft = preview(owner);
      const {selected} = draftSelection(draft);
      if (!selected.size || draft.target_changed) return false;
      // Preserve the original selection while comparing destinations. Persist only
      // eligible additions on confirmation, before sending the new revision.
      if (selected.size !== draft.event_ids.length) owner.pending.event_ids = [...selected];
    }
    owner.closing = true;
    owner.retryEnd = operation === 'leave' ? undefined : operation;
    setClosing(true);
    try {
      await flush(owner);
      if (session.current !== owner || owner.error || owner.redacted) return false;
      if (operation === 'leave') return true;
      if (operation === 'discard') await experienceApi.discard(owner.server);
      const result = operation === 'commit'
        ? await experienceApi.commit(owner.server, `commit-${id}-${owner.server.revision}`)
        : undefined;
      if (session.current !== owner) return false;
      session.current = undefined;
      if (result) {
        const eventId = owner.server.target_experience_id ? owner.server.event_ids[0] : undefined;
        navigate(experiencePath(result.experience_id), {replace:true, state:{calendar, eventId}});
      } else if (fromExperience) {
        navigate(experiencePath(fromExperience), {
          replace:true, state:{calendar, eventId:calendar?.eventId},
        });
      } else navigate(calendar ? '/timeline' : '/timeline/experiences', {replace:true, state:{calendar}});
      return true;
    } catch (err) {
      if (session.current === owner) {
        owner.error = writeError(err);
        if (owner.error === 'unavailable') reset();
        if (owner.error === 'invalid') owner.retryEnd = undefined;
        setError(owner.error);
      }
      return false;
    } finally {
      owner.closing = false;
      if (session.current === owner) {
        setClosing(false);
        if (owner.redacted) void load();
      }
    }
  };

  useEditorNavigation(
    () => !!session.current && (session.current.closing || dirty(session.current)),
    () => {
      const owner = session.current;
      if (!owner || owner.closing) return false;
      if (owner.error || owner.redacted) return !owner.writing && window.confirm(i18n.t('timeline.curate.leaveUnsaved'));
      return finish('leave');
    },
  );

  const retry = () => {
    const owner = session.current;
    if (!owner || owner.redacted) {void load(); return;}
    if (owner.error !== 'failed') {void load('reload'); return;}
    owner.error = undefined; setError(undefined);
    if (owner.retryEnd) void finish(owner.retryEnd);
    else void flush(owner);
  };
  const upload = (file: File) => {
    const owner = session.current;
    if (!owner || owner.redacted) return;
    if (owner.error === 'invalid') {owner.error = undefined; setError(undefined);}
    void flush(owner, file);
  };
  const manual = () => {
    const owner = session.current;
    if (!owner || !draft || owner.writing) return;
    // A new decision replaces the rejected selection, never a failed text edit.
    change({manual:true, event_ids:draft.event_ids, target_experience_id:null}, true);
  };
  const manualBlocked = !!session.current?.jobs.length;
  const recover = session.current && recoverableText(session.current) ? () => void load('recover') : undefined;
  const targetPending = !!session.current && checkingTarget(session.current);
  return {manualBlocked, draft, error, saving, closing, targetPending, confirmDiscard, setConfirmDiscard, retry, change, finish, upload, manual, recover};
}
