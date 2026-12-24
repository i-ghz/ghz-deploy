// Time in the site's timezone: periods, midnights, chart steps.

export const HOUR = 3_600_000;
export const DAY = 86_400_000;

const clocks = new Map(); // one per timezone: making one takes longer than reading it
const clock = (tz) => {
  if (!clocks.has(tz)) clocks.set(tz, new Intl.DateTimeFormat('en-US', { timeZone: tz, hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit' }));
  return clocks.get(tz);
};

/** Offset of a timezone from UTC at a moment, in ms. */
export function tzOffset(tz, at = Date.now()) {
  try {
    const parts = Object.fromEntries(
      clock(tz).formatToParts(new Date(at)).map((p) => [p.type, p.value]),
    );
    const asUtc = Date.UTC(+parts.year, +parts.month - 1, +parts.day, +parts.hour, +parts.minute, +parts.second);
    return Math.round((asUtc - Math.floor(at / 1000) * 1000) / 60_000) * 60_000;
  } catch {
    return 0;
  }
}
/** The date of a moment ('2026-03-29'), and another date that many days later. */
const dateOf = (at, tz) => bucket(at, 'day', tz);
const later = (date, days) => new Date(Date.parse(`${date}T00:00:00Z`) + days * DAY).toISOString().slice(0, 10);
/**
 * The first moment of a date. A date lasts 23 or 25 hours when the clocks change, so midnight is looked up for each one, never
 * counted from another. Where the clocks change at midnight, it is the first moment that has that date.
 */
function startOf(date, tz) {
  const utc = Date.parse(`${date}T00:00:00Z`);
  const [first, second] = [utc - tzOffset(tz, utc - DAY), utc - tzOffset(tz, utc + DAY)].sort((x, y) => x - y);
  return dateOf(first, tz) === date ? first : second;
}
export const midnight = (at, tz) => startOf(dateOf(at, tz), tz);
/** A date typed by someone or sent by a program, or null when it is not one. */
const realDate = (text) => (/^\d{4}-\d{2}-\d{2}$/.test(text || '') && Number.isFinite(Date.parse(`${text}T00:00:00Z`)) ? text : null);

/** The period asked for, in the site's timezone. [from, to[ in ms, and the size of the chart's steps. */
export function period(q, site, now = Date.now()) {
  const tz = site.timezone;
  const today = dateOf(now, tz);
  const p = q.period || '30d';
  /** Whole dates, both included, against as many dates before them. */
  const dates = (first, last) => {
    const count = Math.round((Date.parse(last) - Date.parse(first)) / DAY) + 1;
    const from = startOf(first, tz);
    return { from, to: startOf(later(last, 1), tz), before: count > 0 ? startOf(later(first, -count), tz) : from };
  };
  const back = { today: 0, '7d': 6, '30d': 29, '90d': 89, '12m': 364, '24m': 729 };
  let r;
  if (p === 'yesterday') r = dates(later(today, -1), later(today, -1));
  else if (p === 'custom') r = dates(realDate(q.from) ?? today, realDate(q.to) ?? today);
  else {
    const from = p === 'all' ? midnight(site.created_at, tz) : startOf(later(today, -(Object.hasOwn(back, p) ? back[p] : 29)), tz);
    r = { from, to: now + 1, before: from - (now + 1 - from) };
  }
  const { from, to, before } = r;
  const span = to - from - HOUR; // two dates can last 49 hours
  const step = span <= 2 * DAY ? 'hour' : span <= 120 * DAY ? 'day' : 'month';
  return { name: p, from, to, step, previous: { from: before, to: from } };
}

/** Bucket key of a moment, in the site's timezone. */
export function bucket(ts, step, tz) {
  const local = new Date(ts + tzOffset(tz, ts)).toISOString();
  return step === 'hour' ? local.slice(0, 13) : step === 'day' ? local.slice(0, 10) : local.slice(0, 7);
}
/** `bucket` for many moments. Everything in the same quarter of an hour has the same key: time zones change on those. */
export function bucketer(step, tz) {
  const known = new Map();
  return (ts) => {
    const quarter = Math.floor(ts / 900_000);
    let key = known.get(quarter);
    if (key === undefined) known.set(quarter, (key = bucket(ts, step, tz)));
    return key;
  };
}
export function buckets(r, tz) {
  const out = [];
  let t = r.from;
  const seen = new Set();
  while (t < r.to) {
    const k = bucket(t, r.step, tz);
    if (!seen.has(k)) seen.add(k), out.push(k);
    t += r.step === 'hour' ? HOUR : r.step === 'day' ? DAY : 28 * DAY;
  }
  const last = bucket(r.to - 1, r.step, tz);
  if (!seen.has(last)) out.push(last);
  return out;
}
