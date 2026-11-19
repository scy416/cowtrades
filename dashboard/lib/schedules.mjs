// The live schedule definition, mirroring what is running on the platform.
// Used only to know which slots were expected, so a slot with no message can
// be shown as MISSED.

export const LIVE_SINCE_ISO = "2026-11-19T14:45:00Z"; // 09:45 ET / 22:45 SGT, the pre-flight

const FULL_DAYS = ["2026-11-19", "2026-11-20", "2026-11-23", "2026-11-24", "2026-11-25"];
const HALF_DAYS = ["2026-11-27"];

// Nov 2026 is EST: UTC = ET + 5h. Every slot below is a 15-minute boundary, so
// flooring a UTC timestamp lands on the same boundary as the ET one.
function utc(dateKey, hhmm) {
  return new Date(`${dateKey}T${hhmm}:00-05:00`);
}

function quarterHours(from, to) {
  const out = [];
  for (let t = utc(from, "00:00"); t <= to; t = new Date(t.getTime() + 15 * 60 * 1000)) out.push(t);
  return out;
}

function minutesOf(dateKey, hhmm) {
  return utc(dateKey, hhmm);
}

export function expectedSlots() {
  const slots = [];
  slots.push({ at: utc("2026-11-19", "09:45"), kind: "preflight", label: "pre-flight" });

  for (const day of FULL_DAYS) {
    for (let m = minutesOf(day, "10:00"); m <= minutesOf(day, "14:45"); m = new Date(m.getTime() + 15 * 60 * 1000)) {
      slots.push({ at: m, kind: "cycle", label: "cycle" });
    }
    slots.push({ at: utc(day, "15:45"), kind: "flatten", label: "flatten" });
    slots.push({ at: utc(day, "16:10"), kind: "report", label: "daily report" });
  }

  for (const day of HALF_DAYS) {
    for (let m = minutesOf(day, "10:00"); m <= minutesOf(day, "11:45"); m = new Date(m.getTime() + 15 * 60 * 1000)) {
      slots.push({ at: m, kind: "cycle", label: "cycle" });
    }
    slots.push({ at: utc(day, "12:45"), kind: "flatten", label: "flatten" });
    slots.push({ at: utc(day, "13:10"), kind: "report", label: "daily report" });
  }

  return slots.sort((a, b) => a.at - b.at);
}

export const MISSED_GRACE_MINUTES = 10;

export function slotKey(d) {
  return new Date(Math.floor(d.getTime() / 900000) * 900000).toISOString();
}

export { quarterHours };
