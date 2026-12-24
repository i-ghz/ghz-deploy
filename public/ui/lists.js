// Option lists for the pickers, built from the browser's own data (Intl), so nothing is typed by hand.
import { T, LOCALE } from './words.js';

/** UTC offset of a time zone right now, as "UTC+04:00". */
function offset(zone, at = new Date()) {
  const part = new Intl.DateTimeFormat('en-US', { timeZone: zone, timeZoneName: 'longOffset' }).formatToParts(at).find((p) => p.type === 'timeZoneName')?.value ?? 'GMT';
  return part === 'GMT' ? 'UTC+00:00' : part.replace('GMT', 'UTC');
}

let zones;
/** Every IANA time zone, grouped by region, with its offset and current time. */
export function timeZones() {
  if (zones) return zones;
  const names = Intl.supportedValuesOf?.('timeZone') ?? ['UTC', 'Europe/London', 'America/New_York', 'Asia/Tokyo'];
  const now = new Date();
  const clock = (zone) => now.toLocaleTimeString(LOCALE, { timeZone: zone, hour: '2-digit', minute: '2-digit' });
  zones = ['UTC', ...names.filter((z) => z !== 'UTC')]
    .map((zone) => {
      const [region, ...rest] = zone.split('/');
      const city = (rest.at(-1) ?? zone).replace(/_/g, ' ');
      const o = offset(zone, now);
      const generic = new Intl.DateTimeFormat(LOCALE, { timeZone: zone, timeZoneName: 'longGeneric' }).formatToParts(now).find((p) => p.type === 'timeZoneName')?.value ?? '';
      return {
        value: zone,
        label: zone === 'UTC' ? 'UTC' : city,
        hint: `${o} · ${clock(zone)}`,
        group: zone === 'UTC' ? T.zoneRegions.UTC : T.zoneRegions[region] ?? T.zoneRegions.other,
        keywords: `${zone} ${generic} ${o}`,
      };
    })
    .sort((a, b) => Object.values(T.zoneRegions).indexOf(a.group) - Object.values(T.zoneRegions).indexOf(b.group) || a.label.localeCompare(b.label, LOCALE));
  return zones;
}
