import { describe, expect, it } from "vitest";
import {
  formatDateTimeInZone,
  formatTimeZoneBadge,
  fromZoneDateInputValue,
  normalizeTimeZone,
  parseZoneDateTimeMs,
  toZoneDateInputValue,
  zoneDateInputFromTimestamp,
  zoneNowDateInputValue,
} from "./appTimeZone";

describe("appTimeZone", () => {
  it("normalizes valid IANA timezones and falls back to UTC on invalid values", () => {
    expect(normalizeTimeZone("Europe/Moscow")).toBe("Europe/Moscow");
    expect(normalizeTimeZone("  Europe/Berlin ")).toBe("Europe/Berlin");
    expect(normalizeTimeZone("")).toBe("UTC");
    expect(normalizeTimeZone("Not/A_Zone")).toBe("UTC");
  });

  it("converts UTC and offset ISO timestamps into wall-clock input values for any timezone", () => {
    expect(toZoneDateInputValue("2026-05-01T00:00:00Z", "Europe/Moscow")).toBe("2026-05-01T03:00");
    expect(toZoneDateInputValue("2026-05-01T21:30:00Z", "Europe/Moscow")).toBe("2026-05-02T00:30");
    expect(toZoneDateInputValue("2026-05-01T12:45:00+03:00", "Europe/Moscow")).toBe(
      "2026-05-01T12:45"
    );
    expect(toZoneDateInputValue("2026-05-01T10:00:00Z", "Europe/Berlin")).toBe("2026-05-01T12:00");
    expect(toZoneDateInputValue("2026-01-15T10:00:00Z", "Europe/Berlin")).toBe("2026-01-15T11:00");
    expect(toZoneDateInputValue("2026-05-01T18:15", "Europe/Moscow")).toBe("2026-05-01T18:15");
    expect(toZoneDateInputValue("2026-05-01", "Europe/Moscow")).toBe("2026-05-01T00:00");
    expect(toZoneDateInputValue("", "Europe/Moscow")).toBe("");
  });

  it("parses naive wall-clock strings in the configured timezone including DST", () => {
    expect(parseZoneDateTimeMs("2031-05-20T14:30", "Europe/Moscow")).toBe(
      Date.UTC(2031, 4, 20, 11, 30, 0)
    );
    expect(parseZoneDateTimeMs("2026-07-01T14:00", "Europe/Berlin")).toBe(
      Date.UTC(2026, 6, 1, 12, 0, 0)
    );
    expect(parseZoneDateTimeMs("2026-01-15T14:00", "Europe/Berlin")).toBe(
      Date.UTC(2026, 0, 15, 13, 0, 0)
    );
    expect(parseZoneDateTimeMs("2031-05-20T11:30:00Z", "Europe/Moscow")).toBe(
      Date.UTC(2031, 4, 20, 11, 30, 0)
    );
    expect(parseZoneDateTimeMs("", "Europe/Moscow")).toBeNaN();
    expect(parseZoneDateTimeMs("invalid", "Europe/Moscow")).toBeNaN();
  });

  it("serializes picker values with the timezone's exact offset at that instant", () => {
    expect(fromZoneDateInputValue("2026-05-01T12:45", "Europe/Moscow")).toBe(
      "2026-05-01T12:45:00+03:00"
    );
    expect(fromZoneDateInputValue("2026-07-01T12:45", "Europe/Berlin")).toBe(
      "2026-07-01T12:45:00+02:00"
    );
    expect(fromZoneDateInputValue("2026-01-15T12:45", "Europe/Berlin")).toBe(
      "2026-01-15T12:45:00+01:00"
    );
    expect(fromZoneDateInputValue("", "Europe/Moscow")).toBe("");
  });

  it("formats instants and timezone badges dynamically", () => {
    const utcInstant = Date.UTC(2026, 4, 1, 22, 15, 0);
    expect(zoneNowDateInputValue("Europe/Moscow", utcInstant)).toBe("2026-05-02T01:15");
    expect(zoneDateInputFromTimestamp(utcInstant, "Europe/Moscow")).toBe("2026-05-02T01:15");
    expect(formatDateTimeInZone("2026-05-01T22:15:00Z", "Europe/Moscow", "ru")).toContain("01:15");
    expect(formatDateTimeInZone(null, "Europe/Moscow", "ru")).toBe("—");
    expect(formatTimeZoneBadge("Europe/Moscow", utcInstant)).toBe("Europe/Moscow (UTC+3)");
    expect(formatTimeZoneBadge("Europe/Berlin", utcInstant)).toBe("Europe/Berlin (UTC+2)");
    expect(formatTimeZoneBadge("UTC", utcInstant)).toBe("UTC");
  });
});
