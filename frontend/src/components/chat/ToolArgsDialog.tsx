import { getErrorMessage } from '@/utils/error-handler';
import { useLayoutEffect, useRef, useState } from 'react';
import { createClientTurnId } from '@/domain/chat/state';
import { useTranslation } from 'react-i18next';
import { AlertTriangle, Loader2 } from 'lucide-react';

import type { CommandDescriptor, CommandParameter } from '@/api';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import { Textarea } from '@/components/ui/textarea';

type ToolArgsDialogProps = {
  open: boolean;
  descriptor: CommandDescriptor | null;
  onClose: () => void;
  onRun: (
    descriptor: CommandDescriptor,
    args: Record<string, unknown>,
    invocationText: string,
    idempotencyKey: string,
  ) => Promise<void>;
};

const buildInitial = (descriptor: CommandDescriptor): Record<string, string> => {
  const out: Record<string, string> = {};
  for (const p of descriptor.parameters) {
    if (p.default === undefined || p.default === null) {
      out[p.name] = '';
    } else if (typeof p.default === 'string') {
      out[p.name] = p.default;
    } else if (typeof p.default === 'boolean') {
      out[p.name] = p.default ? 'true' : 'false';
    } else {
      out[p.name] = JSON.stringify(p.default);
    }
  }
  return out;
};

const coerceValue = (
  param: CommandParameter,
  raw: string,
): { value?: unknown; error?: string } => {
  const trimmed = raw.trim();
  if (!trimmed) {
    if (param.required) return { error: 'required' };
    return { value: undefined };
  }
  switch (param.type) {
    case 'string':
      return { value: raw };
    case 'integer': {
      const n = Number(trimmed);
      if (!Number.isSafeInteger(n)) return { error: 'integer' };
      return { value: n };
    }
    case 'float': {
      const n = Number(trimmed);
      if (!Number.isFinite(n)) return { error: 'number' };
      return { value: n };
    }
    case 'boolean':
      if (trimmed === 'true') return { value: true };
      if (trimmed === 'false') return { value: false };
      return { error: 'boolean' };
    case 'array':
    case 'object':
      try {
        const value: unknown = JSON.parse(trimmed);
        if (param.type === 'array') return Array.isArray(value) ? { value } : { error: 'array_json' };
        if (!value || typeof value !== 'object' || Array.isArray(value)) return { error: 'object_json' };
        return { value };
      } catch {
        return { error: param.type === 'array' ? 'array_json' : 'object_json' };
      }
    default:
      return { value: raw };
  }
};

const formatInvocationText = (
  descriptor: CommandDescriptor,
  args: Record<string, unknown>,
): string => {
  const parts: string[] = [`/${descriptor.name}`];
  for (const p of descriptor.parameters) {
    const value = args[p.name];
    if (value === undefined) continue;
    const formatted =
      typeof value === 'string' ? value : JSON.stringify(value);
    parts.push(`${p.name}=${formatted}`);
  }
  return parts.join(' ');
};

export const ToolArgsDialog = ({ open, descriptor, onClose, onRun }: ToolArgsDialogProps) => (
  open && descriptor
    ? <ToolSubmission key={descriptor.name} descriptor={descriptor} onRun={onRun} onClose={onClose} />
    : null
);

function ToolSubmission({
  descriptor, onClose, onRun,
}: Pick<ToolArgsDialogProps, 'onRun' | 'onClose'> & { descriptor: CommandDescriptor }) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState(() => buildInitial(descriptor));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const submissions = useRef(new Map<string, string>());
  const pending = useRef<string | null>(null);
  const params = descriptor.parameters;

  useLayoutEffect(() => () => {
    pending.current = null;
  }, []);

  const handleSubmit = async () => {
    if (pending.current !== null) return;
    const out: Record<string, unknown> = {};
    const nextErrors: Record<string, string> = {};
    for (const p of params) {
      const { value, error } = coerceValue(p, draft[p.name] ?? '');
      if (error) {
        nextErrors[p.name] = error;
        continue;
      }
      if (value !== undefined) {
        out[p.name] = value;
      }
    }
    if (Object.keys(nextErrors).length > 0) {
      setErrors(nextErrors);
      return;
    }
    setErrors({});
    const fingerprint = JSON.stringify(out);
    const key = submissions.current.get(fingerprint) ?? createClientTurnId();
    submissions.current.set(fingerprint, key);
    pending.current = key;
    setSubmitting(true);
    setSubmitError(null);
    try {
      const invocationText = formatInvocationText(descriptor, out);
      await onRun(descriptor, out, invocationText, key);
      if (pending.current === key) onClose();
    } catch (exc) {
      if (pending.current !== key) return;
      const conflict = exc && typeof exc === 'object' && 'status' in exc && exc.status === 409;
      setSubmitError(conflict ? t('chat.commands.conflict') : getErrorMessage(exc) ?? String(exc));
    } finally {
      if (pending.current === key) {
        pending.current = null;
        setSubmitting(false);
      }
    }
  };

  return (
    <Dialog open onOpenChange={(next) => { if (!next && !pending.current) onClose(); }}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            /{descriptor.name}
            {descriptor.dangerous ? (
              <AlertTriangle className="h-4 w-4 text-amber-500 dark:text-status-warning" />
            ) : null}
          </DialogTitle>
          <DialogDescription>
            {descriptor.description || t('chat.commands.dialogDescription', {
              defaultValue: 'Provide the arguments for this command. The result will be inserted into the chat timeline.',
            })}
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-3">
          {params.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              {t('chat.commands.noArguments', { defaultValue: 'This command takes no arguments.' })}
            </p>
          ) : (
            params.map((p) => {
              const errKey = errors[p.name];
              return (
                <label key={p.name} className="block text-sm">
                  <span className="mb-1 flex items-center gap-2 text-muted-foreground">
                    <span className="font-medium text-foreground">{p.name}</span>
                    <span className="text-xs">({p.type})</span>
                    {p.required ? (
                      <span className="text-xs text-destructive">*</span>
                    ) : null}
                  </span>
                  {p.description ? (
                    <span className="mb-1 block text-xs text-muted-foreground">{p.description}</span>
                  ) : null}
                  {p.type === 'boolean' ? (
                    <Switch
                      disabled={submitting}
                      checked={draft[p.name] === 'true'}
                      onCheckedChange={(checked) =>
                        setDraft({ ...draft, [p.name]: checked ? 'true' : 'false' })
                      }
                    />
                  ) : p.type === 'array' || p.type === 'object' ? (
                    <Textarea
                      disabled={submitting}
                      value={draft[p.name] ?? ''}
                      onChange={(e) => setDraft({ ...draft, [p.name]: e.target.value })}
                      rows={3}
                      className="font-mono text-xs"
                      placeholder={p.type === 'array' ? '["a", "b"]' : '{"key": "value"}'}
                    />
                  ) : (
                    <Input
                      disabled={submitting}
                      value={draft[p.name] ?? ''}
                      type={p.type === 'integer' || p.type === 'float' ? 'number' : 'text'}
                      onChange={(e) => setDraft({ ...draft, [p.name]: e.target.value })}
                    />
                  )}
                  {errKey ? (
                    <span className="mt-1 block text-xs text-destructive">
                      {t(`chat.commands.errors.${errKey}`, {
                        defaultValue: `Invalid ${errKey}`,
                      })}
                    </span>
                  ) : null}
                </label>
              );
            })
          )}

          {descriptor.dangerous ? (
            <div className="rounded-md border border-amber-500/40 bg-amber-500/10 p-2 text-xs text-amber-700 dark:status-warning dark:border-status-warning/30">
              {t('chat.commands.dangerousNotice', {
                defaultValue: 'This is a dangerous tool. You will be prompted to approve it.',
              })}
            </div>
          ) : null}

          {submitError ? (
            <p className="text-sm text-destructive">{submitError}</p>
          ) : null}
        </div>

        <DialogFooter>
          <DialogClose asChild>
            <Button type="button" variant="outline" disabled={submitting}>
              {t('chat.commands.cancel', { defaultValue: 'Cancel' })}
            </Button>
          </DialogClose>
          <Button type="button" onClick={() => void handleSubmit()} disabled={submitting}>
            {submitting ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
            {t('chat.commands.run', { defaultValue: 'Run' })}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
