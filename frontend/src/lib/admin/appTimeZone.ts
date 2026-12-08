const EXPLICIT_TZ_RE = /(?:[zZ]|[+-]\d{2}:?\d{2})$/;
const NAIVE_DATETIME_RE = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?$/;
const DATE_ONLY_RE = /^(\d{4})-(\d{2})-(\d{2})$/;

type ZonedParts = {
  year: number;
  month: number;
  day: number;
  hour: number;
  minute: number;
  second: number;
};

/** Return a validated IANA timezone string from backend config, falling back to `"UTC"`. */
export function normalizeTimeZone(raw: unknown): string {
  const candidate = String(raw ?? "").trim();
  if (!candidate) return "UTC";
  try {
    new Intl.DateTimeFormat("en-US", { timeZone: candidate });
    return candidate;
  } catch {
    return "UTC";
  }
}

function zonedParts(timestampMs: number, timeZone: string): ZonedParts {
  const zone = normalizeTimeZone(timeZone);
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: zone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
  }).formatToParts(new Date(timestampMs));
  const lookup = (type: Intl.DateTimeFormatPartTypes): number =>
    Number(parts.find((part) => part.type === type)?.value ?? 0);
  const rawHour = lookup("hour");
  return {
    year: lookup("year"),
    month: lookup("month"),
    day: lookup("day"),
    // Guard against engines that format midnight as 24 even under h23.
    hour: rawHour === 24 ? 0 : rawHour,
    minute: lookup("minute"),
    second: lookup("second"),
  };
}

function wallClockAsUtcMs(parts: ZonedParts): number {
  return Date.UTC(parts.year, parts.month - 1, parts.day, parts.hour, parts.minute, parts.second);
}

function pad2(value: number): string {
  return String(value).padStart(2, "0");
}

function formatOffset(offsetMinutes: number): string {
  if (offsetMinutes === 0) return "+00:00";
  const sign = offsetMinutes >= 0 ? "+" : "-";
  const abs = Math.abs(offsetMinutes);
  const hours = Math.floor(abs / 60);
  const minutes = abs % 60;
  return `${sign}${pad2(hours)}:${pad2(minutes)}`;
}

function wallClockToUtcMs(target: ZonedParts, timeZone: string): number {
  const targetAsUtc = wallClockAsUtcMs(target);
  const firstGuess =
    targetAsUtc + (targetAsUtc - wallClockAsUtcMs(zonedParts(targetAsUtc, timeZone)));
  return firstGuess + (targetAsUtc - wallClockAsUtcMs(zonedParts(firstGuess, timeZone)));
}

/**
 * Convert UTC epoch milliseconds to the `YYYY-MM-DDTHH:mm` wall-clock string
 * expected by `DateInput withTime`, rendered in the backend-configured timezone.
 */
export function zoneDateInputFromTimestamp(timestampMs: number, timeZone: string): string {
  if (!Number.isFinite(timestampMs)) return "";
  const parts = zonedParts(timestampMs, timeZone);
  return `${String(parts.year).padStart(4, "0")}-${pad2(parts.month)}-${pad2(parts.day)}T${pad2(parts.hour)}:${pad2(parts.minute)}`;
}

/** Current wall-clock timestamp in `timeZone` formatted for `DateInput withTime`. */
export function zoneNowDateInputValue(timeZone: string, nowMs: number = Date.now()): string {
  return zoneDateInputFromTimestamp(nowMs, timeZone);
}

/**
 * Convert a persisted ISO-8601 setting or schedule string into the `YYYY-MM-DDTHH:mm`
 * wall-clock string expected by `DateInput withTime` in `timeZone`.
 */
export function toZoneDateInputValue(raw: unknown, timeZone: string): string {
  const text = String(raw || "").trim();
  if (!text) return "";

  if (EXPLICIT_TZ_RE.test(text)) {
    const ms = Date.parse(text);
    if (!Number.isFinite(ms)) return "";
    return zoneDateInputFromTimestamp(ms, timeZone);
  }

  const naiveMatch = NAIVE_DATETIME_RE.exec(text);
  if (naiveMatch) {
    return `${naiveMatch[1]}-${naiveMatch[2]}-${naiveMatch[3]}T${naiveMatch[4]}:${naiveMatch[5]}`;
  }

  const dateOnlyMatch = DATE_ONLY_RE.exec(text);
  if (dateOnlyMatch) {
    return `${dateOnlyMatch[1]}-${dateOnlyMatch[2]}-${dateOnlyMatch[3]}T00:00`;
  }

  return "";
}

/**
 * Parse a `DateInput withTime` value (`YYYY-MM-DDTHH:mm`) or ISO-8601 timestamp
 * into UTC epoch milliseconds, treating naive values as wall-clock time in `timeZone`.
 */
export function parseZoneDateTimeMs(raw: unknown, timeZone: string): number {
  const text = String(raw || "").trim();
  if (!text) return Number.NaN;
  if (EXPLICIT_TZ_RE.test(text)) {
    return Date.parse(text);
  }
  const naiveMatch = NAIVE_DATETIME_RE.exec(text);
  if (naiveMatch) {
    return wallClockToUtcMs(
      {
        year: Number(naiveMatch[1]),
        month: Number(naiveMatch[2]),
        day: Number(naiveMatch[3]),
        hour: Number(naiveMatch[4]),
        minute: Number(naiveMatch[5]),
        second: Number(naiveMatch[6] || 0),
      },
      timeZone
    );
  }
  const dateOnlyMatch = DATE_ONLY_RE.exec(text);
  if (dateOnlyMatch) {
    return wallClockToUtcMs(
      {
        year: Number(dateOnlyMatch[1]),
        month: Number(dateOnlyMatch[2]),
        day: Number(dateOnlyMatch[3]),
        hour: 0,
        minute: 0,
        second: 0,
      },
      timeZone
    );
  }
  return Number.NaN;
}

/**
 * Serialize a `DateInput withTime` value (`YYYY-MM-DDTHH:mm`) into an explicit
 * ISO-8601 timestamp with `timeZone`'s offset at that instant (DST-aware).
 */
export function fromZoneDateInputValue(value: string, timeZone: string): string {
  const text = String(value || "").trim();
  if (!text) return "";
  const match = NAIVE_DATETIME_RE.exec(text);
  if (!match) return text;
  const target: ZonedParts = {
    year: Number(match[1]),
    month: Number(match[2]),
    day: Number(match[3]),
    hour: Number(match[4]),
    minute: Number(match[5]),
    second: Number(match[6] || 0),
  };
  const utcMs = wallClockToUtcMs(target, timeZone);
  const actual = zonedParts(utcMs, timeZone);
  const offsetMinutes = Math.round((wallClockAsUtcMs(actual) - utcMs) / 60_000);
  return `${String(actual.year).padStart(4, "0")}-${pad2(actual.month)}-${pad2(actual.day)}T${pad2(actual.hour)}:${pad2(actual.minute)}:${pad2(actual.second)}${formatOffset(offsetMinutes)}`;
}

/** Format an ISO timestamp for display in the backend-configured `timeZone`. */
export function formatDateTimeInZone(
  value: string | null | undefined,
  timeZone: string,
  locale: string
): string {
  if (!value) return "—";
  const ms = parseZoneDateTimeMs(value, timeZone);
  if (!Number.isFinite(ms)) return value;
  const zone = normalizeTimeZone(timeZone);
  try {
    return new Date(ms).toLocaleString(locale || undefined, { timeZone: zone });
  } catch {
    return new Date(ms).toLocaleString(undefined, { timeZone: zone });
  }
}

/** Render a concise timezone badge label (for example `Europe/Moscow (UTC+3)` or `UTC`). */
export function formatTimeZoneBadge(timeZone: string, nowMs: number = Date.now()): string {
  const zone = normalizeTimeZone(timeZone);
  if (zone === "UTC" || zone === "Etc/UTC") return "UTC";
  const actual = zonedParts(nowMs, zone);
  const offsetMinutes = Math.round((wallClockAsUtcMs(actual) - nowMs) / 60_000);
  const sign = offsetMinutes >= 0 ? "+" : "-";
  const abs = Math.abs(offsetMinutes);
  const hours = Math.floor(abs / 60);
  const minutes = abs % 60;
  const offset = minutes ? `UTC${sign}${hours}:${pad2(minutes)}` : `UTC${sign}${hours}`;
  return `${zone} (${offset})`;
}
