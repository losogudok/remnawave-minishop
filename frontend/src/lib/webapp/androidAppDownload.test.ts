import { describe, expect, it } from "vitest";
import {
  isAndroidClientPlatform,
  normalizedAndroidAppDownloadUrl,
  shouldShowAndroidAppDownload,
} from "./androidAppDownload.js";

describe("androidAppDownload", () => {
  it("normalizes only http(s) download URLs", () => {
    expect(normalizedAndroidAppDownloadUrl("https://example.com/releases/latest/app.apk")).toBe(
      "https://example.com/releases/latest/app.apk"
    );
    expect(normalizedAndroidAppDownloadUrl("  https://example.com/app.apk  ")).toBe(
      "https://example.com/app.apk"
    );
    expect(normalizedAndroidAppDownloadUrl("javascript:alert(1)")).toBe("");
    expect(normalizedAndroidAppDownloadUrl("")).toBe("");
    expect(normalizedAndroidAppDownloadUrl(null)).toBe("");
  });

  it("detects Android clients via Telegram platform, userAgentData, or userAgent", () => {
    expect(isAndroidClientPlatform("android", { userAgent: "Mozilla/5.0" })).toBe(true);
    expect(
      isAndroidClientPlatform("", {
        userAgent: "Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36",
      })
    ).toBe(true);
    expect(
      isAndroidClientPlatform("", {
        userAgent: "Mozilla/5.0",
        userAgentData: { platform: "Android" },
      })
    ).toBe(true);
    expect(
      isAndroidClientPlatform("ios", {
        userAgent: "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)",
      })
    ).toBe(false);
    expect(
      isAndroidClientPlatform("", {
        userAgent: "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
      })
    ).toBe(false);
  });

  it("shows download action only when URL is valid and client is Android", () => {
    const apkUrl = "https://github.com/example/freemanvpn/releases/latest/download/app.apk";
    expect(shouldShowAndroidAppDownload(apkUrl, "android", { userAgent: "" })).toBe(true);
    expect(shouldShowAndroidAppDownload(apkUrl, "ios", { userAgent: "" })).toBe(false);
    expect(shouldShowAndroidAppDownload("", "android", { userAgent: "" })).toBe(false);
    expect(shouldShowAndroidAppDownload(null, "android", { userAgent: "" })).toBe(false);
  });
});
