export interface PairingQrGrant {
  address: string;
  loopback: boolean;
  pairing_token: string;
  network: { listen_host: string; listen_port: number; lan_ips: string[] } | null;
  identity: { server_id: string; identity_key: string };
}

export function localOnly(host: string): boolean {
  const name = host.toLowerCase().replace(/\.$/, '');
  return name === 'localhost' || name.endsWith('.localhost') || /^127\./.test(name) ||
    ['0.0.0.0', '::', '[::]', '::1', '[::1]'].includes(name) || /^\[::ffff:(7f[0-9a-f]{2}:|0:0\])/.test(name);
}

function serialize(grant: PairingQrGrant, addresses: string[]): string {
  return JSON.stringify({
    v: 1, code: grant.pairing_token, addresses,
    ...(addresses.length ? grant.identity : {}),
  });
}

export function pairingQrAddresses(grant: PairingQrGrant): string[] {
  const result: string[] = [];
  const add = (raw: string) => {
    const candidate = new URL(raw);
    if (localOnly(candidate.hostname) || result.includes(candidate.origin)) return;
    const payload = serialize(grant, [...result, candidate.origin]);
    if (result.length < 4 && new TextEncoder().encode(payload).length <= 412) result.push(candidate.origin);
  };
  const primary = new URL(grant.address);
  if (!grant.loopback && !localOnly(primary.hostname)) add(primary.origin);
  if (primary.protocol !== 'http:' || !grant.network) return result;
  const { listen_host: listener, listen_port: port, lan_ips: ips } = grant.network;
  for (const ip of ips) {
    const ipv6 = ip.includes(':');
    if (listener !== ip && listener !== (ipv6 ? '::' : '0.0.0.0')) continue;
    add(`http://${ipv6 ? `[${ip}]` : ip}:${port}`);
  }
  return result;
}

export function buildPairingQrPayload(grant: PairingQrGrant): string {
  return serialize(grant, pairingQrAddresses(grant));
}
