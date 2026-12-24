// The address a request comes from. A header can be written by anyone, so it is read only when TRUST_PROXY says that a
// proxy in front of this server sets it. The address limits wrong passwords and makes the visitor id of the day; it is
// never stored with a visit.
//
//   none         (default) the address of the connection; headers are ignored
//   proxy        one reverse proxy in front (Caddy, nginx, Traefik): the last address of X-Forwarded-For, the one it added
//   cloudflare   Cloudflare in front (proxied DNS or a tunnel): CF-Connecting-IP. Only when nothing else can reach this server:
//                a program that comes in past Cloudflare writes any address it likes in that header
//   2, 3...      that many proxies in front, each one adding an address to X-Forwarded-For. A Cloudflare tunnel, then Traefik: 2.
//                Safe when each proxy only believes the one before it (forwardedHeaders.trustedIPs in Traefik)
import { isIPv6 } from 'node:net';

const READ = {
  none: () => '',
  proxy: (headers) => String(headers['x-forwarded-for'] || '').split(',').at(-1).trim(),
  cloudflare: (headers) => String(headers['cf-connecting-ip'] || '').trim(),
};
/** The address `hops` proxies ago. A shorter list did not come through all of them: its first address was written by the nearest one. */
const hopsAgo = (hops) => (headers) => {
  const list = String(headers['x-forwarded-for'] || '').split(',').map((a) => a.trim());
  return list.at(-hops) ?? list[0];
};
const OWN_HEADER = { proxy: 'x-forwarded-for', cloudflare: 'cf-connecting-ip' };
const FORWARDED = ['cf-connecting-ip', 'x-forwarded-for', 'x-real-ip', 'forwarded'];

/** (req) => address. Says once, in the log, when requests carry an address that this setting does not read. */
export function addressReader(trust = 'none', warn = console.warn) {
  const hops = /^[1-9]$/.test(trust) ? Number(trust) : 0;
  if (!hops && !Object.hasOwn(READ, trust)) throw new Error(`TRUST_PROXY must be ${Object.keys(READ).join(', ')} or a number of proxies (it is "${trust}")`);
  const read = hops ? hopsAgo(hops) : READ[trust];
  const own = hops ? 'x-forwarded-for' : OWN_HEADER[trust];
  let said = false;
  return (req) => {
    const direct = req.socket.remoteAddress ?? '';
    const address = read(req.headers);
    if (!said) {
      // Cloudflare in front of a proxy: the last X-Forwarded-For is a Cloudflare server, not the visitor.
      const unread = trust === 'proxy' && req.headers['cf-connecting-ip'] ? 'cf-connecting-ip' : !address && FORWARDED.find((h) => h !== own && req.headers[h]);
      if (unread) {
        said = true;
        warn(`[proxy] A request carries "${unread}", which TRUST_PROXY=${trust} does not read, so its address is taken as ${address || direct}. If this server is behind a proxy, set TRUST_PROXY=cloudflare or TRUST_PROXY=proxy: without it, all visitors share one address.`);
      }
    }
    return address || direct;
  };
}

/** What a limit counts: an IPv4 address, or the /64 of an IPv6 one. One connection owns a whole /64, so a limit per address would stop nobody. */
export function network(address) {
  const v4 = /^(?:::ffff:)?(\d+\.\d+\.\d+\.\d+)$/i.exec(address);
  if (v4) return v4[1];
  if (!isIPv6(address)) return address.slice(0, 64);
  const [left, right] = address.split('::').map((half) => half.split(':').filter(Boolean));
  const groups = right ? [...left, ...Array(Math.max(0, 8 - left.length - right.length)).fill('0'), ...right] : left;
  return groups.slice(0, 4).map((g) => parseInt(g, 16).toString(16)).join(':') + '::/64';
}
