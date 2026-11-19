// Reads .env files server-side only. Values are returned to callers and are
// never logged, echoed or written anywhere.
import { existsSync, readFileSync } from "node:fs";

export function loadEnv(paths) {
  const out = {};
  for (const p of paths) {
    if (!existsSync(p)) continue;
    let text;
    try {
      text = readFileSync(p, "utf8");
    } catch {
      continue;
    }
    for (const raw of text.split(/\r?\n/)) {
      const line = raw.trim();
      if (!line || line.startsWith("#")) continue;
      const eq = line.indexOf("=");
      if (eq < 0) continue;
      const key = line.slice(0, eq).trim();
      let val = line.slice(eq + 1).trim();
      if (
        (val.startsWith('"') && val.endsWith('"')) ||
        (val.startsWith("'") && val.endsWith("'"))
      ) {
        val = val.slice(1, -1);
      }
      out[key] = val;
    }
  }
  return out;
}

export function mask(keyPresent) {
  return keyPresent ? "set" : "missing";
}
