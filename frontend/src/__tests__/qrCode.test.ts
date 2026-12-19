import { createHash } from 'node:crypto';
import { expect, it } from 'vitest';
import { encodeQrMatrix } from '@/components/connections/qrCode';

// Row-major matrices produced independently by QRCode (Byte/M) at masks 0, 7 and 0.
it.each([
  ['Magi', 21, 'b136209996e10a73d664b8ba8200d0d9167417f08a6977e4ca66eaf28c83f5aa'],
  ['京都🚌', 21, 'ae10240bf7553735f0f4aae8e2c0426fe72c4c43b4ca4444b8de387af061774a'],
  ['x'.repeat(412), 77, '18dc007515645131a78c51966a0dd90711f5fb35cffdef39b5741357eaa54b74'],
] as const)('matches independent QR matrices including both format copies %#', (text, size, hash) => {
  const matrix = encodeQrMatrix(text);
  expect(matrix.size).toBe(size);
  expect(createHash('sha256').update(matrix.modules.flat().map(Number).join('')).digest('hex')).toBe(hash);
});

it('bounds version 15 by UTF-8 octets', () => {
  expect(encodeQrMatrix('🚌'.repeat(103)).size).toBe(77);
  expect(() => encodeQrMatrix('🚌'.repeat(103) + '!')).toThrow(/capacity/);
});
