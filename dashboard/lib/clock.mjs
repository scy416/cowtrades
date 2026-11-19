// Time helpers. All display is derived from Intl, so nothing depends on the
// host's timezone. Slot arithmetic is safe on 15-minute boundaries: ET is a
// whole number of hours behind UTC (EST, Nov 2026), so quarter hours align.

export const TZ_ET = "America/New_York";
export const TZ_SGT = "Asia/Singapore";
export const SLOT_MS = 15 * 60 * 1000;

const fmts = new Map();
function formatter(tz) {
  if (!fmts.has(tz)) {
    fmts.set(
      tz,
      new Intl.DateTimeFormat("en-CA", {
        timeZone: tz,
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
        hour12: false,
      }),
    );
  }
  return fmts.get(tz);
}

export function parts(d, tz) {
  const o = {};
  for (const p of formatter(tz).formatToParts(d)) {
    if (p.type !== "literal") o[p.type] = p.value;
  }
  if (o.hour === "24") o.hour = "00";
  return o;
}

export function fmtClock(d, tz) {
  const p = parts(d, tz);
  return `${p.year}-${p.month}-${p.day} ${p.hour}:${p.minute}:${p.second}`;
}

export function fmtSGT(d) {
  return `${fmtClock(d, TZ_SGT)} SGT`;
}

export function fmtET(d) {
  return `${fmtClock(d, TZ_ET)} ET`;
}

export function etWeekday(d) {
  const p = parts(d, TZ_ET);
  return new Date(Date.UTC(+p.year, +p.month - 1, +p.day)).getUTCDay();
}

export function etHM(d) {
  const p = parts(d, TZ_ET);
  return `${p.hour}:${p.minute}`;
}

export function etDateKey(d) {
  const p = parts(d, TZ_ET);
  return `${p.year}-${p.month}-${p.day}`;
}

// 10:00–15:45 ET, Monday–Friday. Fri Nov 27 is a half day (ends 12:45 ET).
export function inMarketHours(d) {
  const wd = etWeekday(d);
  if (wd === 0 || wd === 6) return false;
  const p = parts(d, TZ_ET);
  const mins = +p.hour * 60 + +p.minute;
  const isHalfDay = etDateKey(d) === "2026-11-27";
  return mins >= 600 && mins <= (isHalfDay ? 765 : 945);
}

export function slotOf(d) {
  return new Date(Math.floor(d.getTime() / SLOT_MS) * SLOT_MS);
}

// Accepts ISO strings with any fractional precision and epoch ms.
export function toDate(value) {
  if (value instanceof Date) return value;
  if (typeof value === "number") return new Date(value < 1e12 ? value * 1000 : value);
  const m = String(value).match(/^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d+)?(Z|[+-]\d{2}:\d{2})?$/);
  if (m) return new Date(`${m[1]}${(m[2] || "").slice(0, 4)}${m[3] || "Z"}`);
  return new Date(String(value).replace(/(\.\d{3})\d+/, "$1"));
}

export function minutesBetween(a, b) {
  return Math.round((a.getTime() - b.getTime()) / 60000);
}
