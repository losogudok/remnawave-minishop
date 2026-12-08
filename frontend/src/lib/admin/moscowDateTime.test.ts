import { describe, expect, it } from "vitest";
import {
  fromMoscowDateInputValue,
  moscowNowDateInputValue,
  toMoscowDateInputValue,
} from "./moscowDateTime";

describe("moscowDateTime", () => {
  it("converts UTC and explicit-offset ISO timestamps into Moscow wall-clock input values", () => {
    expect(toMoscowDateInputValue("2026-05-01T00:00:00Z")).toBe("2026-05-01T03:00");
    expect(toMoscowDateInputValue("2026-05-01T21:30:00Z")).toBe("2026-05-02T00:30");
    expect(toMoscowDateInputValue("2026-05-01T12:45:00+03:00")).toBe("2026-05-01T12:45");
    expect(toMoscowDateInputValue("2026-05-01T10:00:00-02:00")).toBe("2026-05-01T15:00");
  });

  it("preserves naive wall-clock and date-only values as Moscow time", () => {
    expect(toMoscowDateInputValue("2026-05-01T18:15")).toBe("2026-05-01T18:15");
    expect(toMoscowDateInputValue("2026-05-01 18:15:59")).toBe("2026-05-01T18:15");
    expect(toMoscowDateInputValue("2026-05-01")).toBe("2026-05-01T00:00");
    expect(toMoscowDateInputValue("")).toBe("");
    expect(toMoscowDateInputValue(null)).toBe("");
  });

  it("serializes picker values with an explicit +03:00 Moscow offset", () => {
    expect(fromMoscowDateInputValue("2026-05-01T12:45")).toBe("2026-05-01T12:45:00+03:00");
    expect(fromMoscowDateInputValue("")).toBe("");
  });

  it("formats an instant as current Moscow wall-clock time", () => {
    const utcInstant = Date.UTC(2026, 4, 1, 22, 15, 0);
    expect(moscowNowDateInputValue(utcInstant)).toBe("2026-05-02T01:15");
  });
});
