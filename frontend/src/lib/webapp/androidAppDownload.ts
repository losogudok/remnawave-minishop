import { detectInstallPlatformKey } from "./installGuideRuntime.js";

type NavigatorLike = {
  userAgent?: string;
  userAgentData?: { platform?: string };
};

const PLATFORM_CANDIDATES = ["android", "androidTV", "ios", "macos", "windows", "linux"];

export function isAndroidClientPlatform(
  telegramPlatform = "",
  nav: NavigatorLike | null = typeof navigator === "undefined" ? null : (navigator as NavigatorLike)
): boolean {
  const detected = detectInstallPlatformKey(PLATFORM_CANDIDATES, telegramPlatform, nav);
  return detected === "android" || detected === "androidTV";
}

export function normalizedAndroidAppDownloadUrl(rawUrl: unknown): string {
  const text = String(rawUrl ?? "").trim();
  if (!text) return "";
  try {
    const parsed = new URL(text);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return "";
    return text;
  } catch {
    return "";
  }
}

export function shouldShowAndroidAppDownload(
  rawUrl: unknown,
  telegramPlatform = "",
  nav: NavigatorLike | null = typeof navigator === "undefined" ? null : (navigator as NavigatorLike)
): boolean {
  return (
    Boolean(normalizedAndroidAppDownloadUrl(rawUrl)) &&
    isAndroidClientPlatform(telegramPlatform, nav)
  );
}
