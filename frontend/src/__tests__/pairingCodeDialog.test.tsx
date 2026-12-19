import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
const { pairing, runtime, t } = vi.hoisted(() => ({ pairing: vi.fn(), runtime: { apiBaseUrl: 'https://magi.example/api' }, t: (key: string) => key }));
vi.mock('@/api/modules/server', () => ({ serverApi: { pairingGrant: pairing, pairingIdentity: async () => identity } }));
vi.mock('@/runtime/config', () => ({ getRuntimeConfig: () => runtime }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t }) }));
const identity = { server_id: '11111111-1111-4111-8111-111111111111', identity_key: 'A'.repeat(43) + '=' };
import { PairingCodeDialog } from '@/components/connections/PairingCodeDialog';
import { buildPairingQrPayload, pairingQrAddresses } from '@/components/connections/pairingQr';
import { encodeQrMatrix, qrSvgPath } from '@/components/connections/qrCode';
const grant = { network: { listen_host: '127.0.0.1', listen_port: 52936, lan_ips: ['192.168.1.9', '100.100.0.8'] }, pairing_token: 'a1b2c3d4'.repeat(8), expires_at_ms: Date.now() + 1800000 };
const open = () => fireEvent.click(screen.getByRole('button', { name: 'connections.access.createCode' }));
const close = () => fireEvent.click(within(screen.getByRole('dialog')).getAllByRole('button', { name: 'common.close' })[0]);
beforeEach(() => { runtime.apiBaseUrl = 'https://magi.example/api'; pairing.mockReset(); pairing.mockResolvedValue(grant); });

it('opens immediately during generation and lets users retry a failed request', async () => {
  let reject!: (error: Error) => void;
  pairing.mockImplementationOnce(() => new Promise((_, failure) => { reject = failure; }));
  render(<PairingCodeDialog />);
  open();
  expect(screen.getByRole('dialog')).toBeInTheDocument();
  expect(screen.getByRole('status')).toHaveTextContent('connections.access.generating');
  await act(async () => reject(new Error('Offline')));
  expect(screen.getByRole('alert')).toHaveTextContent('connections.access.generateFailed');
  fireEvent.click(screen.getByRole('button', { name: 'connections.access.regenerate' }));
  expect(await screen.findByLabelText('connections.pairingCode')).toHaveValue(grant.pairing_token);
});

it('discards closed-dialog results even when a new request has already finished', async () => {
  let resolve!: (value: typeof grant) => void;
  pairing.mockImplementationOnce(() => new Promise((finish) => { resolve = finish; }));
  render(<PairingCodeDialog />);
  open(); close(); open();
  expect(await screen.findByLabelText('connections.pairingCode')).toHaveValue(grant.pairing_token);
  await act(async () => resolve({ ...grant, pairing_token: 'stale-code' }));
  expect(screen.getByLabelText('connections.pairingCode')).toHaveValue(grant.pairing_token);
  close();
  expect(screen.queryByDisplayValue(grant.pairing_token)).not.toBeInTheDocument();
});

it('copies the complete code and keeps it readable if clipboard access fails', async () => {
  const original = Object.getOwnPropertyDescriptor(navigator, 'clipboard');
  const writeText = vi.fn().mockRejectedValueOnce(new Error('Denied')).mockResolvedValue(undefined);
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
  try {
    render(<PairingCodeDialog />); open();
    await screen.findByLabelText('connections.pairingCode');
    fireEvent.click(screen.getByRole('button', { name: 'connections.access.copy' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('connections.access.copyFailed');
    expect(screen.getByLabelText('connections.pairingCode')).toHaveValue(grant.pairing_token);
    fireEvent.click(screen.getByRole('button', { name: 'connections.access.copy' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'connections.access.copied' })).toBeInTheDocument());
    expect(writeText).toHaveBeenLastCalledWith(grant.pairing_token);
  } finally {
    if (original) Object.defineProperty(navigator, 'clipboard', original);
    else Reflect.deleteProperty(navigator, 'clipboard');
  }
});


it('distinguishes a loopback connection from private IPs and an unknown remote endpoint', async () => {
  runtime.apiBaseUrl = 'http://127.0.0.1:52936/api';
  render(<PairingCodeDialog />); open();
  expect(await screen.findByLabelText('connections.pairingCode')).toHaveAttribute('type', 'text');
  expect(screen.getByLabelText('connections.address')).toHaveValue('http://127.0.0.1:52936');
  expect(screen.getByText('192.168.1.9')).toBeInTheDocument();
  expect(screen.getByText('100.100.0.8')).toBeInTheDocument();
  expect(screen.getByText('connections.access.remoteAddressUnknown')).toBeInTheDocument();
  expect(screen.getByText('connections.access.localNetworkHint')).toBeInTheDocument();
  expect(screen.queryByDisplayValue('http://192.168.1.9:52936')).not.toBeInTheDocument();
});

it('keeps the actual HTTPS entry point and its port instead of substituting a server IP', async () => {
  runtime.apiBaseUrl = 'https://magi.example:8443/api';
  render(<PairingCodeDialog />); open();
  expect(await screen.findByLabelText('connections.address')).toHaveValue('https://magi.example:8443');
  expect(screen.getByText('192.168.1.9')).toBeInTheDocument();
  expect(screen.queryByText('connections.access.remoteAddressUnknown')).not.toBeInTheDocument();
  expect(screen.getByText('connections.access.remoteNetworkHint')).toBeInTheDocument();
});

it('still shows the pairing code when listener metadata is unavailable', async () => {
  pairing.mockResolvedValue({ ...grant, network: null });
  render(<PairingCodeDialog />); open();
  expect(await screen.findByLabelText('connections.pairingCode')).toHaveValue(grant.pairing_token);
  expect(screen.getByText('connections.access.networkUnavailable')).toBeInTheDocument();
  expect(screen.getByRole('img', { name: 'connections.access.qrLabel' })).toBeInTheDocument();
});

it('builds versioned QR pairing payloads with only reachable non-loopback addresses', async () => {
  const remotePayload = JSON.parse(buildPairingQrPayload({
    address: 'https://magi.example:8443',
    loopback: false,
    identity, pairing_token: grant.pairing_token,
    network: { listen_host: '127.0.0.1', listen_port: 52936, lan_ips: ['192.168.1.9'] },
  })) as { v: number; code: string; addresses: string[] };
  expect(remotePayload).toEqual({
    ...identity, v: 1,
    code: grant.pairing_token,
    addresses: ['https://magi.example:8443'],
  });

  expect(pairingQrAddresses({
    address: 'http://127.0.0.1:52936',
    loopback: true,
    identity, pairing_token: grant.pairing_token,
    network: { listen_host: '0.0.0.0', listen_port: 52936, lan_ips: ['192.168.1.9', 'fd00::1'] },
  })).toEqual(['http://192.168.1.9:52936']);

  expect(pairingQrAddresses({
    address: 'http://127.0.0.1:52936',
    loopback: true,
    identity, pairing_token: grant.pairing_token,
    network: { listen_host: '127.0.0.1', listen_port: 52936, lan_ips: ['192.168.1.9'] },
  })).toEqual([]);

  const matrix = encodeQrMatrix(JSON.stringify(remotePayload));
  expect(matrix.size).toBeGreaterThanOrEqual(21);
  expect(qrSvgPath(matrix)).toContain('M4 4');

  runtime.apiBaseUrl = 'http://127.0.0.1:52936/api';
  render(<PairingCodeDialog />); open();
  expect(await screen.findByRole('img', { name: 'connections.access.qrLabel' })).toBeInTheDocument();
  expect(screen.getByText('connections.access.qrCodeOnlyHint')).toBeInTheDocument();
  close();
  expect(screen.queryByRole('img', { name: 'connections.access.qrLabel' })).not.toBeInTheDocument();
});

it('retains the listener scope, transport and encoder budget', () => {
  const network = { listen_host: '10.0.0.2', listen_port: 80, lan_ips: ['10.0.0.1', '10.0.0.2'] };
  const local = { ...grant, identity, address: 'http://127.0.0.2', loopback: true, network };
  expect(pairingQrAddresses(local)).toEqual(['http://10.0.0.2']);
  expect(pairingQrAddresses({ ...local, address: 'https://api.example', loopback: false })).toEqual(['https://api.example']);
  const many = { ...local, network: { ...network, listen_host: '0.0.0.0', lan_ips: Array.from({ length: 32 }, (_, i) => '10.0.0.' + (i + 1)) } };
  expect(pairingQrAddresses(many)).toHaveLength(4);
  expect(new TextEncoder().encode(buildPairingQrPayload(many)).length).toBeLessThanOrEqual(412);
  const long = { ...local, network: null, loopback: false, address: 'https://' + ('long.'.repeat(45)) + 'example' };
  expect(JSON.parse(buildPairingQrPayload(long))).toEqual({ v: 1, addresses: [], code: grant.pairing_token });
});
