import { describe, expect, it } from 'vitest';
import { canReadSourceMedia, sourceAccountLabel, sourceBindingKey, sourceMediaAccountSchema } from './sourceIdentity';

describe('source identities', () => {
  const account = { connection_id: 'home', connection_display_name: 'Pictures' };
  const other = { connection_id: 'work', connection_display_name: ' Pictures ' };
  const binding = { ...account, source_name: 'library', plugin_id: 'photos', connection_revision: 1 };

  it('requires the host binding and its current state before media access', () => {
    expect(sourceMediaAccountSchema.safeParse({ ...binding, enabled: true }).success).toBe(true);
    for (const invalid of [{ plugin_id: '' }, { connection_revision: -1 }, { enabled: 'yes' }]) {
      expect(sourceMediaAccountSchema.safeParse({ ...binding, enabled: true, ...invalid }).success).toBe(false);
    }
  });

  it('distinguishes identical names without tying identity to a display label', () => {
    expect(sourceAccountLabel(account, [account, other])).toBe('Pictures · home');
    expect(sourceAccountLabel(other, [account, other])).toBe('Pictures · work');
    expect(sourceAccountLabel(other, [other])).toBe('Pictures');
    expect(sourceAccountLabel({ ...account, connection_display_name: '' }, [])).toBe('home');
    const renamed = { ...binding, connection_display_name: 'Renamed' };
    expect(sourceBindingKey(renamed)).toBe(sourceBindingKey(binding));
  });

  it.each([{ connection_revision: 2 }, { source_name: 'archive' }, { plugin_id: 'other' }, { connection_id: 'work' }])(
    'invalidates consent for a different binding %j', change => {
      expect(sourceBindingKey({ ...binding, ...change })).not.toBe(sourceBindingKey(binding));
    });

  it.each([{ enabled: false }, { available: false }, { activation_required: true }, { status: 'disabled' }, { status: 'setup_required' }])(
    'disallows unavailable media %j', change => {
      expect(canReadSourceMedia({ enabled: true, ...change })).toBe(false);
    });
});
