const MOSCOW_OFFSET_SUFFIX = "+03:00";
const MOSCOW_OFFSET_MS = 3 * 60 * 60 * 1000;
const EXPLICIT_TZ_RE = /(?:[zZ]|[+-]\d{2}:?\d{2})$/;
const NAIVE_DATETIME_RE = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})(?::\d{2}(?:\.\d+)?)?$/;
const DATE_ONLY_RE = /^(\d{4}-\d{2}-\d{2})$/;

function formatUtcDateAsInput(date: Date): string {
  const year = String(date.getUTCFullYear()).padStart(4, "0");
  const month = String(date.getUTCMonth() + 1).padStart(2, "0");
  const day = String(date.getUTCDate()).padStart(2, "0");
  const hours = String(date.getUTCHours()).padStart(2, "0");
  const minutes = String(date.getUTCMinutes()).padStart(2, "0");
  return `${year}-${month}-${day}T${hours}:${minutes}`;
}

/**
 * Convert a persisted ISO-8601 setting value into the `YYYY-MM-DDTHH:mm` wall-clock
 * string expected by `DateInput withTime`, always displayed in Moscow time (UTC+3).
 */
export function toMoscowDateInputValue(raw: unknown): string {
  const text = String(raw || "").trim();
  if (!text) return "";

  if (EXPLICIT_TZ_RE.test(text)) {
    const ms = Date.parse(text);
    if (!Number.isFinite(ms)) return "";
    return formatUtcDateAsInput(new Date(ms + MOSCOW_OFFSET_MS));
  }

  const naiveMatch = NAIVE_DATETIME_RE.exec(text);
  if (naiveMatch) {
    return `${naiveMatch[1]}T${naiveMatch[2]}`;
  }

  const dateOnlyMatch = DATE_ONLY_RE.exec(text);
  if (dateOnlyMatch) {
    return `${dateOnlyMatch[1]}T00:00`;
  }

  return "";
}

/**
 * Convert a `DateInput withTime` value (`YYYY-MM-DDTHH:mm`) into an explicit
 * Moscow-offset ISO-8601 timestamp (`YYYY-MM-DDTHH:mm:00+03:00`).
 */
export function fromMoscowDateInputValue(value: string): string {
  const text = String(value || "").trim();
  if (!text) return "";
  const match = NAIVE_DATETIME_RE.exec(text);
  if (!match) return text;
  return `${match[1]}T${match[2]}:00${MOSCOW_OFFSET_SUFFIX}`;
}

/** Current Moscow (UTC+3) wall-clock timestamp formatted for `DateInput withTime`. */
export function moscowNowDateInputValue(nowMs: number = Date.now()): string {
  return formatUtcDateAsInput(new Date(nowMs + MOSCOW_OFFSET_MS));
}
