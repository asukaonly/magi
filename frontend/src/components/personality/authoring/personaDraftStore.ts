import { z } from 'zod';
import { presentationSchema } from './personaPresentation';
import { personalityConfigSchema } from '@/api/modules/personas';
import { centerSessionStorage, centerStorageKey } from '@/runtime/center-storage';
import { isFreeform } from './freeform';

export const editDraftSchema = z.object({
  revision: z.number().nonnegative(),
  original: personalityConfigSchema,
  presentation: presentationSchema,
  config: personalityConfigSchema,
  alternate: personalityConfigSchema.optional(),
}).refine(({ alternate, config }) => !alternate || isFreeform(config) !== isFreeform(alternate));

/** Cache only typed drafts for this center and content epoch, never provider settings. */
export function createPersonaDraftStore<T>(schema: z.ZodType<T>, area: string) {
  const scope = centerStorageKey('');
  const memory = new Map<string, T | null>();
  const key = (id: string) => 'magi.personas.' + area + '.' + id;
  return {
    read(id: string): T | null {
      if (scope !== centerStorageKey('')) return null;
      if (memory.has(id)) return memory.get(id) ?? null;
      try {
        const stored = centerSessionStorage().getItem(key(id));
        if (!stored) return null;
        const parsed = schema.safeParse(JSON.parse(stored) as unknown);
        return parsed.success ? parsed.data : null;
      } catch {
        return null;
      }
    },
    write(id: string, value: T | null): void {
      if (scope !== centerStorageKey('')) return;
      memory.set(id, value);
      try {
        if (value === null) centerSessionStorage().removeItem(key(id));
        else centerSessionStorage().setItem(key(id), JSON.stringify(value));
      } catch {
        // Keep the in-memory draft when web storage is unavailable.
      }
    },
  };
}
