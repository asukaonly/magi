export interface PairingQrGrant {
  address: string;
  loopback: boolean;
  pairing_token: string;
  network: { listen_host: string; listen_port: number; lan_ips: string[] } | null;
}

const LOOPBACK_HOSTS = new Set(['127.0.0.1', 'localhost', '::1', '[::1]']);

function formatHostUrl(ip: string, port: number): string {
  const host = ip.includes(':') && !ip.startsWith('[') ? `[${ip}]` : ip;
  return `http://${host}:${port}`;
}

export function pairingQrAddresses(grant: PairingQrGrant): string[] {
  const result: string[] = [];
  const add = (candidate: string) => {
    if (!result.includes(candidate)) result.push(candidate);
  };
  if (!grant.loopback) {
    add(grant.address);
  }
  if (grant.network && !LOOPBACK_HOSTS.has(grant.network.listen_host.toLowerCase())) {
    for (const ip of grant.network.lan_ips) {
      if (ip && !LOOPBACK_HOSTS.has(ip.toLowerCase())) {
        add(formatHostUrl(ip, grant.network.listen_port));
      }
    }
  }
  return result;
}

export function buildPairingQrPayload(grant: PairingQrGrant): string {
  return JSON.stringify({
    v: 1,
    code: grant.pairing_token,
    addresses: pairingQrAddresses(grant),
  });
}
